from django.apps import AppConfig


class ServerConfig(AppConfig):
    name = "takeone_server"
    label = "takeone_server"
    verbose_name = "A website's own server"
    default_auto_field = "django.db.models.BigAutoField"
