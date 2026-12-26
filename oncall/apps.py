from django.apps import AppConfig


class OncallConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "oncall"
    verbose_name = "On-call"

    def ready(self):
        # What is past is written down before a change could rewrite it.
        from . import signals  # noqa: F401
