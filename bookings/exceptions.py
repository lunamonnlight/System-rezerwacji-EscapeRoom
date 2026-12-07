from rest_framework import status
from rest_framework.exceptions import APIException


class Conflict(APIException):
    """409 – konflikt stanu zasobu (np. termin już zarezerwowany)."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "Konflikt stanu zasobu."
    default_code = "conflict"
