from .models import Profile


def is_staff_member(user):
    """Pracownik = rola 'staff' w profilu albo superuser Django."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, "profile", None)
    return bool(profile and profile.role == Profile.Role.STAFF)
