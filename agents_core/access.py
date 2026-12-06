"""
Reglas de acceso a agentes.

Un agente guarda credenciales de bases de datos GIS, así que no basta con
estar autenticado:

- Lo usa (lo ve, lanza runs, pinta sus capas) su propietario, el staff y,
  si no tiene propietario, cualquier usuario: los agentes sin propietario son
  los compartidos / anteriores a la existencia del campo `owner`.
- Lo modifica o borra solo su propietario o el staff. Un agente sin
  propietario solo lo modifica el staff.
"""
from django.db.models import Q


def is_agent_admin(user) -> bool:
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


def visible_agents(user, queryset=None):
    from .models import Agent

    qs = Agent.objects.all() if queryset is None else queryset
    if not (user and user.is_authenticated):
        return qs.none()
    if is_agent_admin(user):
        return qs
    return qs.filter(Q(owner=user) | Q(owner__isnull=True))


def can_manage_agent(user, agent) -> bool:
    if not (user and user.is_authenticated):
        return False
    if is_agent_admin(user):
        return True
    return agent.owner_id is not None and agent.owner_id == user.pk
