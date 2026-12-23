from django.utils.translation import gettext_lazy as _

# User Types
GRM_MANAGER_CHOICE = "grm_manager"
CASE_MANAGER_CHOICE = "case_manager"
FACILITATOR_CHOICE = "facilitator"
SUPERVISOR_CHOICE = "supervisor"
GRM_MANAGER_DISPLAY = _("GRM Manager")
CASE_MANAGER_DISPLAY = _("Case Manager")
FACILITATOR_DISPLAY = _("Facilitator")
SUPERVISOR_DISPLAY = _("Supervisor")

USER_TYPE_CHOICES = [
    (GRM_MANAGER_CHOICE, GRM_MANAGER_DISPLAY),
    (CASE_MANAGER_CHOICE, CASE_MANAGER_DISPLAY),
    (FACILITATOR_CHOICE, FACILITATOR_DISPLAY),
    (SUPERVISOR_CHOICE, SUPERVISOR_DISPLAY),
]

MAP_USER_TYPE = {
    GRM_MANAGER_CHOICE: GRM_MANAGER_DISPLAY,
    CASE_MANAGER_CHOICE: CASE_MANAGER_DISPLAY,
    FACILITATOR_CHOICE: FACILITATOR_DISPLAY,
    SUPERVISOR_CHOICE: SUPERVISOR_DISPLAY,
}

# Success Messages
USER_CREATED_SUCCESS_MESSAGE = _("User '%(name)s' was successfully created.")
USER_UPDATED_SUCCESS_MESSAGE = _("User '%(name)s' was successfully updated.")

# Error Messages
USER_CREATION_ERROR_MESSAGE = _("There was an error creating the user. Please try again.")
DEPARTMENT_REQUIRED_MESSAGE = _("Department is required for Case Managers.")
DEPARTMENT_ASSIGNMENT_ERROR_MESSAGE = _(
    "Department '%(dept)s' already has a head: %(head)s. You must unassign the current head first."
)
ADMINISTRATIVE_REGION_REQUIRED_MESSAGE = _("Administrative level is required.")
COMMITTEE_ACCOUNT_EXISTS_MESSAGE = _(
    "A committee account already exists for '%(dept)s' in '%(region)s': %(name)s. Only one account per committee is allowed."
)
VILLAGES_ONLY_ERROR_MESSAGE = _("Only villages (regions without sub-regions) can be selected: %(regions)s.")
