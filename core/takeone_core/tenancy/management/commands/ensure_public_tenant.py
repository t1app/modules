from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from takeone_core.tenancy.models import PUBLIC_SLUG, Domain, Tenant
from takeone_core.tenancy.resolve import normalize_host


class Command(BaseCommand):
    help = "Create the public tenant and a Domain for each TAKEONE_PLATFORM_HOSTS entry."

    def handle(self, *args, **options):
        if settings.TAKEONE_TENANCY != "multi":
            raise CommandError("Only needed in multi tenancy mode.")
        public, _ = Tenant.objects.get_or_create(
            slug=PUBLIC_SLUG,
            defaults={"title": "take.one", "status": Tenant.Status.ACTIVE},
        )
        for i, host in enumerate(settings.TAKEONE_PLATFORM_HOSTS):
            domain, _ = Domain.objects.get_or_create(
                domain=normalize_host(host), defaults={"tenant": public, "is_primary": i == 0}
            )
            if domain.tenant_id != public.pk:
                raise CommandError(f"{domain.domain} belongs to tenant {domain.tenant}.")
        self.stdout.write(f"public tenant ok: {', '.join(settings.TAKEONE_PLATFORM_HOSTS)}")
