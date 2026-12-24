from django.db import OperationalError, ProgrammingError, connection
from django.urls import path

from wizard import views
from wizard.registry import get_all_wizard_steps

app_name = "wizard"

urlpatterns = [
    path("", views.CustomizationWizardView.as_view(), name="customization_wizard"),
    path("wizard-section-list", views.WizardSectionListView.as_view(), name="wizard_section_list"),
    path("download-regions-sample", views.DownloadRegionsSampleView.as_view(), name="download_regions_sample"),
    path("next-step/<int:step>/", views.NextStepView.as_view(), name="next_step"),
    path("import-configuration/", views.ConfigurationImportView.as_view(), name="import_configuration"),
]



def _wizard_sections_table_exists():
    """
    The URLs are also loaded by ``migrate`` on a new database: look for the table first, so that
    no failing query is sent (PostgreSQL would log it as an error at the first start).
    """
    from wizard.models import WizardSection

    try:
        return WizardSection._meta.db_table in connection.introspection.table_names()
    except (OperationalError, ProgrammingError):
        return False


# One URL per wizard step, generated from the sections stored in the database
if _wizard_sections_table_exists():
    for step_config in get_all_wizard_steps().values():
        step = step_config['step']
        view_class = step_config['view_class']
        urlpatterns.append(path(f"setup-step-{step}", view_class.as_view(), name=f"setup_step_{step}"))
