"""
Evalúa el planner contra una suite de casos.

    python manage.py eval_planner
    python manage.py eval_planner --cases evals/planner_cases.json --model gpt-4o --repeat 3
    python manage.py eval_planner --only nearby-portales --json salida.json --min-pass-rate 0.9

Llama al LLM real: necesita OPENAI_API_KEY y consume tokens. No ejecuta tools
ni guarda nada en la base de datos.
"""
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.test.utils import override_settings

from agents_llm.evals import load_suite, run_suite


class Command(BaseCommand):
    help = "Evalúa el planner con una suite de casos (usa el LLM real)."

    def add_arguments(self, parser):
        parser.add_argument("--cases", default="evals/planner_cases.json")
        parser.add_argument("--model", default="", help="Modelo a evaluar (por defecto, AGENTS_DEFAULT_LLM_MODEL).")
        parser.add_argument("--only", action="append", default=[], help="Id de caso; se puede repetir.")
        parser.add_argument("--repeat", type=int, default=1, help="Veces que se planifica cada caso.")
        parser.add_argument("--json", dest="json_out", default="", help="Guarda el informe completo en este fichero.")
        parser.add_argument("--min-pass-rate", type=float, default=0.0,
                            help="Sale con error si la tasa de aciertos queda por debajo (0-1).")

    def handle(self, *args, **opts):
        try:
            suite = load_suite(opts["cases"])
        except (OSError, ValueError) as exc:
            raise CommandError(f"No se pudo leer {opts['cases']}: {exc}")
        from agents_llm import client as llm_client

        try:
            llm_client.get_llm_client()
            model = opts["model"] or llm_client.default_model()
        except RuntimeError as exc:
            raise CommandError(f"La evaluación llama al LLM real: {exc}")
        self.stdout.write(
            f"Proveedor: {llm_client.llm_provider()} · modelo: {model} · casos: {opts['cases']}"
        )

        def show(result):
            mark = self.style.SUCCESS("PASA ") if result["passed"] else self.style.ERROR("FALLA")
            self.stdout.write(
                f"{mark} {result['id']:<34} {result['latency_ms']:>6} ms  {' -> '.join(result['tools']) or '-'}"
            )
            for failure in result["failures"]:
                self.stdout.write(f"        {failure}")

        with override_settings(AGENTS_DEFAULT_LLM_MODEL=model):
            report = run_suite(suite, only=opts["only"] or None, repeat=opts["repeat"], on_result=show)
        report["model"] = model

        summary = report["summary"]
        if not summary["cases"]:
            raise CommandError("Ningún caso coincide con --only.")
        self.stdout.write(
            f"\n{summary['passed']}/{summary['cases']} casos pasan ({summary['pass_rate']:.0%}) · "
            f"latencia media {summary['latency_ms_avg']} ms, máxima {summary['latency_ms_max']} ms · "
            f"tokens: {summary['prompt_tokens']} de entrada ({summary['cached_tokens']} en caché), "
            f"{summary['completion_tokens']} de salida"
        )
        if opts["json_out"]:
            with open(opts["json_out"], "w", encoding="utf-8") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
            self.stdout.write(f"Informe: {opts['json_out']}")
        if summary["pass_rate"] < opts["min_pass_rate"]:
            raise CommandError(
                f"Tasa de aciertos {summary['pass_rate']:.0%} por debajo del mínimo {opts['min_pass_rate']:.0%}."
            )
