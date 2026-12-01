"""Role-based permission classes. These are the source of truth for access
control; the UI only mirrors them."""
from rest_framework.permissions import BasePermission

from .models import User


class HasRole(BasePermission):
    allowed_roles: tuple[str, ...] = ()
    message = "Your role does not allow this action."

    def has_permission(self, request, view) -> bool:
        user = request.user
        return bool(
            user and user.is_authenticated and user.is_active and user.role in self.allowed_roles
        )


class IsAdmin(HasRole):
    allowed_roles = (User.Role.ADMIN,)
    message = "Only admins can manage users."


class IsAuditorOrAdmin(HasRole):
    allowed_roles = (User.Role.AUDITOR, User.Role.ADMIN)
    message = "Only auditors and admins can view the dashboard."


class IsTechnicianOrAdmin(HasRole):
    allowed_roles = (User.Role.TECHNICIAN, User.Role.ADMIN)
    message = "Only technicians and admins can load or unload pallets."
