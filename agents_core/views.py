from rest_framework import permissions, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from .models import Agent, Run, RunFeedback, RunStep
from .serializers import (
    AgentSerializer,
    RunSerializer,
    RunStepSerializer,
    RunTraceSerializer,
)
from .access import can_manage_agent, visible_agents
from .runner import execute_run


def _truthy(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _apply_feedback_to_episode(run, rating: int) -> None:
    """
    Actualiza Episode.success con la valoración del usuario y recalcula
    EpisodePattern.success_rate para que los pattern_hints mejoren con el tiempo.
    """
    from .models import Episode, EpisodePattern
    try:
        episode = run.episode
    except Exception:
        return

    user_success = rating == 1
    episode.success = user_success
    episode.save(update_fields=["success", "updated_at"])

    matching = Episode.objects.filter(
        goal_signature=episode.goal_signature,
        domain=episode.domain,
        tool_sequence_signature=episode.tool_sequence_signature,
    )
    sample_size = matching.count()
    success_count = matching.filter(success=True).count()

    EpisodePattern.objects.filter(
        goal_signature=episode.goal_signature,
        domain=episode.domain,
        tool_sequence_signature=episode.tool_sequence_signature,
    ).update(
        sample_size=sample_size,
        success_count=success_count,
        failure_count=sample_size - success_count,
        success_rate=success_count / sample_size if sample_size else 0.0,
    )


def _run_inspect(agent):
    """
    Ejecuta la introspección GIS del agente y persiste el catálogo.
    No lanza excepciones — los errores se devuelven como string en gis_layers_catalog.
    """
    from agents_gis.inspect import inspect_agent_gis
    from django.utils import timezone
    try:
        catalog = inspect_agent_gis(agent)
        agent.gis_layers_catalog = catalog
        agent.gis_catalog_updated_at = timezone.now()
        agent.save(update_fields=["gis_layers_catalog", "gis_catalog_updated_at"])
        return None  # sin error
    except Exception as exc:
        return str(exc)


class AgentAccessPermission(permissions.BasePermission):
    """Leer: quien puede usar el agente. Escribir: propietario o staff."""

    message = "Solo el propietario del agente o un administrador puede modificarlo."

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        return can_manage_agent(request.user, obj)


class AgentViewSet(viewsets.ModelViewSet):
    queryset = Agent.objects.all().order_by("-id")
    serializer_class = AgentSerializer
    permission_classes = [permissions.IsAuthenticated, AgentAccessPermission]

    def get_queryset(self):
        return visible_agents(self.request.user).order_by("-id")

    def perform_create(self, serializer):
        agent = serializer.save(owner=self.request.user)
        if agent.gis_db_connections:
            _run_inspect(agent)

    def perform_update(self, serializer):
        # Re-inspeccionar solo si el payload incluye gis_db_connections
        agent = serializer.save()
        if "gis_db_connections" in self.request.data and agent.gis_db_connections:
            _run_inspect(agent)

    @action(detail=True, methods=["post"])
    def inspect(self, request, pk=None):
        """POST /api/agents/{id}/inspect/ — Dispara la introspección GIS manualmente."""
        agent = self.get_object()
        if not agent.gis_db_connections:
            return Response(
                {"error": "The agent has no GIS connections configured."},
                status=400,
            )
        error = _run_inspect(agent)
        agent.refresh_from_db()
        data = self.get_serializer(agent).data
        if error:
            data["inspect_error"] = error
        return Response(data)


class RunViewSet(viewsets.ModelViewSet):
    queryset = Run.objects.select_related("agent", "memory", "episode").all().order_by("-id")
    serializer_class = RunSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = (
            Run.objects.select_related("agent", "memory", "episode")
            .filter(user=self.request.user)
            .order_by("-id")
        )

        params = self.request.query_params
        tool = (params.get("tool") or "").strip().lower()
        layer = (params.get("layer") or "").strip().lower()
        analysis_type = (params.get("analysis_type") or "").strip().lower()
        verification_status = (params.get("verification_status") or "").strip().lower()
        domain = (params.get("domain") or "").strip().lower()
        goal_signature = (params.get("goal_signature") or "").strip().lower()

        if tool:
            qs = qs.filter(memory__tools_search__icontains=tool)
        if layer:
            qs = qs.filter(memory__layers_search__icontains=layer)
        if analysis_type:
            qs = qs.filter(memory__analysis_types_search__icontains=analysis_type)
        if verification_status:
            qs = qs.filter(memory__verification_status=verification_status)
        if domain:
            qs = qs.filter(memory__domain=domain)
        if goal_signature:
            qs = qs.filter(memory__goal_signature__icontains=goal_signature)

        return qs

    def perform_create(self, serializer):
        agent = serializer.validated_data.get("agent")
        if agent is not None and not visible_agents(self.request.user).filter(pk=agent.pk).exists():
            raise PermissionDenied("No tienes acceso a este agente.")
        serializer.save(user=self.request.user)

    @action(detail=True, methods=["post"])
    def execute(self, request, pk=None):
        """
        POST /api/runs/{id}/execute/
        Ejecuta el run y devuelve el resultado al terminar.

        Con `?async=true` (o `{"async": true}` en el cuerpo) responde 202 al
        momento y el run corre en segundo plano (en un hilo o en la cola del
        worker, según AGENTS_RUN_EXECUTOR); el avance se consulta en
        `GET /api/runs/{id}/progress/`.
        """
        from .background import ALREADY_RUNNING, BUSY, claim_run, start_background_run

        run = self.get_object()
        already = Response({"error": "The run is already executing."}, status=409)

        if _truthy(request.query_params.get("async", request.data.get("async"))):
            outcome = start_background_run(run)
            if outcome == BUSY:
                return Response(
                    {"error": "Too many runs are executing. Try again in a few seconds."},
                    status=429,
                )
            if outcome == ALREADY_RUNNING:
                return already
            return Response(RunSerializer(run).data, status=202)

        if not claim_run(run):
            return already
        run = execute_run(run)
        return Response(RunSerializer(run).data)

    @action(detail=True, methods=["get"])
    def progress(self, request, pk=None):
        """
        GET /api/runs/{id}/progress/?after=<idx>
        Estado del run y los pasos registrados después de `after`, sin sus
        entradas ni salidas (para eso está `/steps/`). Pensado para sondear
        mientras el run corre en segundo plano.
        """
        run = self.get_object()
        try:
            after = max(0, int(request.query_params.get("after", 0)))
        except (TypeError, ValueError):
            after = 0

        steps = []
        qs = RunStep.objects.filter(run=run, idx__gt=after).order_by("idx")
        for step in qs.only("idx", "kind", "name", "latency_ms", "error", "output_json", "created_at"):
            output = step.output_json if isinstance(step.output_json, dict) else {}
            steps.append({
                "idx": step.idx,
                "kind": step.kind,
                "name": step.name,
                "ok": bool(output.get("ok", True)) and not step.error,
                "reused": bool(output.get("reused")),
                "latency_ms": step.latency_ms,
                "error": step.error,
                "created_at": step.created_at,
            })

        done = run.status in ("succeeded", "failed")
        return Response({
            "id": run.pk,
            "status": run.status,
            "done": done,
            "error": run.error,
            "final_text": run.final_text if done else "",
            "last_idx": steps[-1]["idx"] if steps else after,
            "steps": steps,
        })

    @action(detail=True, methods=["get"])
    def steps(self, request, pk=None):
        run = self.get_object()
        qs = RunStep.objects.filter(run=run).order_by("idx")
        return Response(RunStepSerializer(qs, many=True).data)

    @action(detail=True, methods=["get"])
    def trace(self, request, pk=None):
        run = self.get_object()
        return Response(RunTraceSerializer(run).data)

    @action(detail=True, methods=["get"])
    def geojson(self, request, pk=None):
        """
        GET /api/runs/{id}/geojson/
        FeatureCollection con lo que el run resalta en el mapa.

        La consulta la construye el backend a partir de la selección del run
        (capa + ids); no se ejecuta SQL escrito por el LLM. Un run sin nada
        que resaltar devuelve una colección vacía.
        """
        from django.conf import settings as dj_settings
        from agents_gis.context import set_agent_context, _current_agent
        from .map_selection import selection_for_run, selection_to_features

        run = self.get_object()
        limit = int(getattr(dj_settings, "AGENTS_FINAL_GEOJSON_LIMIT", 500))
        selection = selection_for_run(run)

        # Contexto GIS del agente: conexión y esquema propios
        _ctx_token = set_agent_context(run.agent)
        try:
            features, truncated = selection_to_features(
                selection, list(run.agent.gis_layers_catalog or []), limit
            )
        finally:
            _current_agent.reset(_ctx_token)

        return Response({
            "type": "FeatureCollection",
            "features": features,
            "run_id": run.pk,
            "total": len(features),
            "truncated": truncated,
        })

    @action(detail=True, methods=["post"])
    def feedback(self, request, pk=None):
        """
        POST /api/runs/{id}/feedback/
        Body: {"rating": 1 | -1, "comment": "..."}

        Guarda la valoración del usuario y actualiza Episode.success
        y EpisodePattern.success_rate con la señal real del usuario.
        """
        run = self.get_object()

        rating = request.data.get("rating")
        if rating not in (1, -1):
            return Response({"error": "rating must be 1 or -1"}, status=400)

        comment = (request.data.get("comment") or "").strip()

        feedback, _ = RunFeedback.objects.update_or_create(
            run=run,
            defaults={"user": request.user, "rating": rating, "comment": comment},
        )

        _apply_feedback_to_episode(run, rating)

        return Response({
            "run": run.pk,
            "rating": rating,
            "comment": comment,
        }, status=200)
