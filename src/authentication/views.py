from django.contrib.auth import authenticate
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.http import urlsafe_base64_decode
from django.utils.translation import gettext_lazy as _
from django.views import View
from drf_yasg import openapi
from drf_yasg.utils import swagger_auto_schema
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import ValidationError
from rest_framework.generics import CreateAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.constants import (
    CITIZEN_CREATE_ERROR_MESSAGE,
    FACILITATOR_NOT_FOUND_ERROR_MESSAGE,
    INACTIVE_USER_ERROR_MESSAGE,
    INVALID_INPUT_ERROR_MESSAGE,
    LOGIN_ERROR_MESSAGE,
    LOGIN_SUCCESS_MESSAGE,
    MOBILE_ACCOUNT_NOT_ALLOWED_ERROR_MESSAGE,
    PASSWORD_RESET_REQUEST_MESSAGE,
)
from authentication.forms import PasswordResetRequestForm
from authentication.mobile import build_mobile_profile, get_mobile_account_type
from authentication.models import Citizen, User
from authentication.passwords import PASSWORD_RULE_MESSAGE, is_valid_password
from authentication.serializers import (
    CitizenRegistrationSerializer,
    FacilitatorProfileSerializer,
    LoginSerializer,
    PasswordResetSerializer,
)
from authentication.services import PasswordResetService
from authentication.utils import get_validation_code
from grm.constants import (
    CITIZEN_SUCCESS_MESSAGE,
    EMAIL_ERROR_MESSAGE,
    PASSWORD_CONFIRMATION_ERROR_MESSAGE,
    USERNAME_ERROR_MESSAGE,
    VALIDATION_FAILED_MESSAGE,
)


class BaseLoginAPIView(APIView):
    """
    Base API endpoint for user authentication and token generation.

    Subclasses can extend `extra_validations(user)` to add specific checks
    (e.g., require that the user has a Citizen profile).
    """

    authentication_classes = []  # No authentication required
    permission_classes = []  # No permissions required

    def extra_validations(self, user):
        """
        Hook for subclasses to add extra validation on the authenticated user.
        Must raise a Response if validation fails.
        """
        return None

    def handle_login(self, username, password):
        """
        Core login logic shared by all login views.
        """
        # Check if user exists and active
        try:
            user = User.objects.get(username=username)
        except User.DoesNotExist:
            user = None

        if user is not None and not user.is_active:
            return Response(
                {"error": INACTIVE_USER_ERROR_MESSAGE},
                status=status.HTTP_403_FORBIDDEN,
            )

        user = authenticate(username=username, password=password)
        if user is None:
            return Response(
                {"error": LOGIN_ERROR_MESSAGE},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Subclass hook
        extra_error = self.extra_validations(user)
        if extra_error:
            return extra_error

        # Get or create token for the user
        token, _ = Token.objects.get_or_create(user=user)

        # Login = a use of the app (last use), not an action on the issues
        user.last_login = user.last_seen = timezone.now()
        user.save(update_fields=['last_login', 'last_seen'])

        return Response(
            {
                "token": token.key,
                "user_id": user.id,
                "username": user.username,
                "message": LOGIN_SUCCESS_MESSAGE,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        """
        Handle POST request for user authentication.

        Validates user credentials and returns authentication token.

        Args:
            request: HTTP request containing username and password

        Returns:
            Response: JSON response with token and user info or error message
        """
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {
                    "error": INVALID_INPUT_ERROR_MESSAGE,
                    "details": serializer.errors,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        username = self.resolve_username(serializer.validated_data["username"])
        password = serializer.validated_data["password"]

        return self.handle_login(username, password)

    def resolve_username(self, username):
        """Hook for subclasses to map the submitted identifier to a username."""
        return username


class LoginAPIView(BaseLoginAPIView):
    """
    API endpoint for user authentication and token generation.

    This view authenticates users with username/password and returns
    an authentication token for subsequent API requests.

    Authentication is not required for this endpoint as it's used to obtain tokens.
    """

    @swagger_auto_schema(
        operation_summary="User Login",
        operation_description="Authenticate user credentials and return authentication token.",
        request_body=LoginSerializer,
        responses={
            200: openapi.Response(
                description="Login successful",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'token': openapi.Schema(
                            type=openapi.TYPE_STRING, description="Authentication token for API requests"
                        ),
                        'user_id': openapi.Schema(
                            type=openapi.TYPE_INTEGER, description="Unique identifier for the authenticated user"
                        ),
                        'username': openapi.Schema(
                            type=openapi.TYPE_STRING, description="Username of the authenticated user"
                        ),
                        'message': openapi.Schema(type=openapi.TYPE_STRING, description="Success message"),
                    },
                ),
            ),
            400: openapi.Response(
                description="Bad request - Invalid input data",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'error': openapi.Schema(
                            type=openapi.TYPE_STRING, description="Error message describing the validation issue"
                        ),
                        'details': openapi.Schema(
                            type=openapi.TYPE_OBJECT, description="Field-specific validation errors"
                        ),
                    },
                ),
            ),
            401: openapi.Response(
                description="Unauthorized - Invalid credentials",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'error': openapi.Schema(type=openapi.TYPE_STRING, description="Authentication error message"),
                    },
                ),
            ),
            403: openapi.Response(
                description="Forbidden - User account is inactive",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'error': openapi.Schema(type=openapi.TYPE_STRING, description="Account status error message"),
                    },
                ),
            ),
        },
        tags=['Authentication'],
    )
    def post(self, request):
        return super().post(request)

    def resolve_username(self, username):
        """
        The mobile login screen asks for an email: accept the account email as well as the
        username (committee accounts created from the dashboard have a separate username).
        """
        if "@" in username and not User.objects.filter(username=username).exists():
            user = User.objects.filter(email__iexact=username).only("username").first()
            if user:
                return user.username
        return username

    def extra_validations(self, user):
        """The mobile app is only for committee accounts and facilitators."""
        if get_mobile_account_type(user) is None:
            return Response(
                {"error": MOBILE_ACCOUNT_NOT_ALLOWED_ERROR_MESSAGE},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None


class CitizenLoginAPIView(BaseLoginAPIView):
    """
    API endpoint for user authentication and token generation.

    This view authenticates users with username/password and returns
    an authentication token for subsequent API requests.

    Authentication is not required for this endpoint as it's used to obtain tokens.
    """

    @swagger_auto_schema(
        operation_summary="Citizen Login",
        operation_description="Authenticate user credentials and return authentication token. "
        "Only users linked to a Citizen profile are allowed.",
        request_body=LoginSerializer,
        responses={
            200: openapi.Response(
                description="Login successful",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'token': openapi.Schema(
                            type=openapi.TYPE_STRING, description="Authentication token for API requests"
                        ),
                        'user_id': openapi.Schema(
                            type=openapi.TYPE_INTEGER, description="Unique identifier for the authenticated user"
                        ),
                        'username': openapi.Schema(
                            type=openapi.TYPE_STRING, description="Username of the authenticated user"
                        ),
                        'message': openapi.Schema(type=openapi.TYPE_STRING, description="Success message"),
                    },
                ),
            ),
            400: openapi.Response(
                description="Bad request - Invalid input data",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'error': openapi.Schema(
                            type=openapi.TYPE_STRING, description="Error message describing the validation issue"
                        ),
                        'details': openapi.Schema(
                            type=openapi.TYPE_OBJECT, description="Field-specific validation errors"
                        ),
                    },
                ),
            ),
            401: openapi.Response(
                description="Unauthorized - Invalid credentials or missing Citizen relation",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'error': openapi.Schema(type=openapi.TYPE_STRING, description="Authentication error message"),
                    },
                ),
            ),
            403: openapi.Response(
                description="Forbidden - User account is inactive",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'error': openapi.Schema(type=openapi.TYPE_STRING, description="Account status error message"),
                    },
                ),
            ),
        },
        tags=['Authentication'],
    )
    def post(self, request):
        return super().post(request)

    def extra_validations(self, user):
        if not hasattr(user, "citizen"):
            return Response(
                {"error": LOGIN_ERROR_MESSAGE},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        return None


class CitizenRegistrationCreateAPIView(CreateAPIView):
    """
    API View for registering new Citizens.

    This view handles the creation of new User accounts and associated Citizen instances.
    No authentication is required for registration.
    """

    serializer_class = CitizenRegistrationSerializer
    authentication_classes = []  # No authentication required
    permission_classes = []  # No permissions required

    @swagger_auto_schema(
        operation_summary="Register a new citizen",
        operation_description="""
        Register a new citizen account. Creates both a User and associated Citizen record.

        **No authentication required for this endpoint.**
        """,
        tags=['Authentication'],
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            required=['username', 'phone_number', 'password', 'confirm_password'],
            properties={
                'username': openapi.Schema(
                    type=openapi.TYPE_STRING,
                    format=openapi.FORMAT_PASSWORD,
                    description='Unique username for the account',
                    example='john.doe@example.com',
                ),
                'first_name': openapi.Schema(
                    type=openapi.TYPE_STRING, description='First name of the citizen', example='John', max_length=150
                ),
                'last_name': openapi.Schema(
                    type=openapi.TYPE_STRING, description='Last name of the citizen', example='Doe', max_length=150
                ),
                'email': openapi.Schema(
                    type=openapi.TYPE_STRING,
                    format=openapi.FORMAT_EMAIL,
                    description='Unique email address for the account',
                    example='john.doe@example.com',
                ),
                'phone_number': openapi.Schema(
                    type=openapi.TYPE_STRING,
                    description='Phone number of the citizen',
                    example='987 765 543',
                    max_length=45,
                ),
                'password': openapi.Schema(
                    type=openapi.TYPE_STRING,
                    format=openapi.FORMAT_PASSWORD,
                    description='Account password (must meet security requirements)',
                    example='SecurePassword123!',
                ),
                'confirm_password': openapi.Schema(
                    type=openapi.TYPE_STRING,
                    format=openapi.FORMAT_PASSWORD,
                    description='Password confirmation (must match password)',
                    example='SecurePassword123!',
                ),
            },
        ),
        responses={
            201: openapi.Response(
                description="Citizen registered successfully",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'message': openapi.Schema(type=openapi.TYPE_STRING, example=CITIZEN_SUCCESS_MESSAGE),
                        'data': openapi.Schema(
                            type=openapi.TYPE_OBJECT,
                            properties={
                                'id': openapi.Schema(type=openapi.TYPE_INTEGER, description='User ID', example=42),
                                'username': openapi.Schema(
                                    type=openapi.TYPE_STRING,
                                    format=openapi.FORMAT_EMAIL,
                                    description='Username',
                                    example='john.doe@example.com',
                                ),
                                'email': openapi.Schema(
                                    type=openapi.TYPE_STRING,
                                    format=openapi.FORMAT_EMAIL,
                                    description='User email address',
                                    example='john.doe@example.com',
                                ),
                                'phone_number': openapi.Schema(
                                    type=openapi.TYPE_STRING,
                                    description='User phone number',
                                    example='987 765 543',
                                ),
                                'first_name': openapi.Schema(
                                    type=openapi.TYPE_STRING, description='User first name', example='John'
                                ),
                                'last_name': openapi.Schema(
                                    type=openapi.TYPE_STRING, description='User last name', example='Doe'
                                ),
                            },
                        ),
                    },
                ),
            ),
            400: openapi.Response(
                description="Bad Request - Validation Failed",
                examples={
                    "application/json": {
                        "message": VALIDATION_FAILED_MESSAGE,
                        "errors": {
                            "username": [USERNAME_ERROR_MESSAGE],
                            "email": [EMAIL_ERROR_MESSAGE],
                            "confirm_password": [PASSWORD_CONFIRMATION_ERROR_MESSAGE],
                            "password": ["This password is too short. It must contain at least 8 characters."],
                        },
                    }
                },
            ),
            500: openapi.Response(
                description="Internal Server Error",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'message': openapi.Schema(type=openapi.TYPE_STRING, example=CITIZEN_CREATE_ERROR_MESSAGE)
                    },
                ),
            ),
        },
    )
    def post(self, request, *args, **kwargs):
        """
        Register a new citizen.

        Creates a new User account and associated Citizen record.

        Args:
            request: HTTP request object containing registration data

        Returns:
            Response: JSON response with created user data or error details
        """
        try:
            serializer = self.get_serializer(data=request.data)

            if serializer.is_valid():
                user = serializer.save()

                response_data = {
                    'id': user.id,
                    'username': user.username,
                    'email': user.email,
                    'phone_number': user.phone_number,
                    'first_name': user.first_name,
                    'last_name': user.last_name,
                }

                return Response(
                    {'message': CITIZEN_SUCCESS_MESSAGE, 'data': response_data},
                    status=status.HTTP_201_CREATED,
                )
            else:
                return Response(
                    {'message': VALIDATION_FAILED_MESSAGE, 'errors': serializer.errors},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        except ValidationError as e:
            return Response(
                {'message': VALIDATION_FAILED_MESSAGE, 'errors': e.detail},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {'message': CITIZEN_CREATE_ERROR_MESSAGE, 'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class CitizenDetailAPIView(APIView):
    """
    Retrieve detailed citizen and user information for the authenticated user,
    including serialized age_group, group, and group_2 from issues serializers.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary="Retrieve Citizen information (authenticated user)",
        operation_description=(
            "Fetches detailed user and related citizen information for the currently authenticated user. "
            "Includes serialized fields for `age_group`, `group`, `group_2`, `created_date`, and `updated_date`."
        ),
        tags=['Citizens'],
        responses={
            200: openapi.Response(
                description="Detailed Citizen information retrieved successfully.",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        "first_name": openapi.Schema(type=openapi.TYPE_STRING, description="User's first name"),
                        "last_name": openapi.Schema(type=openapi.TYPE_STRING, description="User's last name"),
                        "phone_number": openapi.Schema(type=openapi.TYPE_STRING, description="User's phone number"),
                        "email": openapi.Schema(type=openapi.TYPE_STRING, description="User's email address"),
                        "gender": openapi.Schema(type=openapi.TYPE_STRING, description="Citizen's gender"),
                        "age_group": openapi.Schema(
                            type=openapi.TYPE_OBJECT,
                            description="Serialized age group details",
                            properties={
                                "id": openapi.Schema(type=openapi.TYPE_INTEGER, description="Age group ID"),
                                "name": openapi.Schema(type=openapi.TYPE_STRING, description="Age group name"),
                                "created_date": openapi.Schema(type=openapi.TYPE_STRING, format="date-time"),
                                "updated_date": openapi.Schema(type=openapi.TYPE_STRING, format="date-time"),
                            },
                            nullable=True,
                        ),
                        "group": openapi.Schema(
                            type=openapi.TYPE_OBJECT,
                            description="Serialized citizen group details",
                            properties={
                                "id": openapi.Schema(type=openapi.TYPE_INTEGER, description="Group ID"),
                                "name": openapi.Schema(type=openapi.TYPE_STRING, description="Group name"),
                                "type": openapi.Schema(type=openapi.TYPE_STRING, description="Group type"),
                                "created_date": openapi.Schema(type=openapi.TYPE_STRING, format="date-time"),
                                "updated_date": openapi.Schema(type=openapi.TYPE_STRING, format="date-time"),
                            },
                            nullable=True,
                        ),
                        "group_2": openapi.Schema(
                            type=openapi.TYPE_OBJECT,
                            description="Serialized secondary citizen group details",
                            properties={
                                "id": openapi.Schema(type=openapi.TYPE_INTEGER, description="Group ID"),
                                "name": openapi.Schema(type=openapi.TYPE_STRING, description="Group name"),
                                "type": openapi.Schema(type=openapi.TYPE_STRING, description="Group type"),
                                "created_date": openapi.Schema(type=openapi.TYPE_STRING, format="date-time"),
                                "updated_date": openapi.Schema(type=openapi.TYPE_STRING, format="date-time"),
                            },
                            nullable=True,
                        ),
                        "created_date": openapi.Schema(type=openapi.TYPE_STRING, format="date-time"),
                        "updated_date": openapi.Schema(type=openapi.TYPE_STRING, format="date-time"),
                    },
                ),
            ),
            401: "Unauthorized – authentication credentials not provided or invalid.",
            404: "Citizen not found for this user.",
        },
    )
    def get(self, request):
        user = request.user
        citizen_auth = get_object_or_404(Citizen, user=user)
        issues_citizen = citizen_auth.citizen

        # Lazy imports to avoid circular imports
        from issues.serializers import CitizenAgeGroupSerializer, CitizenGroupSerializer

        # Serialize related nested objects if they exist
        age_group_data = CitizenAgeGroupSerializer(issues_citizen.age_group).data if issues_citizen.age_group else None
        group_data = CitizenGroupSerializer(issues_citizen.group).data if issues_citizen.group else None
        group_2_data = CitizenGroupSerializer(issues_citizen.group_2).data if issues_citizen.group_2 else None

        data = {
            "first_name": user.first_name,
            "last_name": user.last_name,
            "phone_number": user.phone_number,
            "email": user.email,
            "age_group": age_group_data,
            "gender": getattr(issues_citizen, "gender", None),
            "group": group_data,
            "group_2": group_2_data,
            "created_date": issues_citizen.created_date,
            "updated_date": issues_citizen.updated_date,
        }

        return Response(data, status=status.HTTP_200_OK)


class CitizenUpdateAPIView(APIView):
    """
    Update citizen and user fields (PATCH) for the authenticated user.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary="Update Citizen and User fields (authenticated user)",
        operation_description=(
            "Allows partial update (PATCH) of fields in both User and related Citizen models "
            "for the currently authenticated user."
        ),
        tags=['Citizens'],
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            properties={
                "first_name": openapi.Schema(type=openapi.TYPE_STRING),
                "last_name": openapi.Schema(type=openapi.TYPE_STRING),
                "phone_number": openapi.Schema(type=openapi.TYPE_STRING),
                "email": openapi.Schema(type=openapi.TYPE_STRING),
                "age_group_id": openapi.Schema(type=openapi.TYPE_INTEGER),
                "gender": openapi.Schema(type=openapi.TYPE_STRING),
                "group_id": openapi.Schema(type=openapi.TYPE_INTEGER),
                "group_2_id": openapi.Schema(type=openapi.TYPE_INTEGER),
            },
        ),
        responses={200: "Citizen information updated successfully."},
    )
    def patch(self, request):
        user = request.user
        citizen_auth = get_object_or_404(Citizen, user=user)
        issues_citizen = citizen_auth.citizen
        data = request.data

        # Update user fields
        for field in ["first_name", "last_name", "phone_number", "email"]:
            if field in data:
                setattr(user, field, data[field])
        user.save()

        # Update issues citizen fields
        for field in ["age_group_id", "gender", "group_id", "group_2_id"]:
            if field in data:
                setattr(issues_citizen, field, data[field])
        issues_citizen.save()

        response_data = {
            "first_name": user.first_name,
            "last_name": user.last_name,
            "phone_number": user.phone_number,
            "email": user.email,
            "age_group_id": getattr(issues_citizen, "age_group_id", None),
            "gender": getattr(issues_citizen, "gender", None),
            "group_id": getattr(issues_citizen, "group_id", None),
            "group_2_id": getattr(issues_citizen, "group_2_id", None),
        }

        return Response(response_data, status=status.HTTP_200_OK)


class PasswordResetAPIView(APIView):
    """
    API endpoint for requesting a password reset.

    This view allows users to request a password reset by providing
    their registered email address. If the email exists in the system,
    a password reset token and UID are generated and sent to the user's email.

    Authentication is not required for this endpoint.
    """

    authentication_classes = []
    permission_classes = []

    @swagger_auto_schema(
        operation_summary="Password Reset Request",
        operation_description="Send password reset instructions to a user via email.",
        request_body=PasswordResetSerializer,
        responses={
            200: openapi.Response(
                description="Password reset email sent successfully",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={"message": openapi.Schema(type=openapi.TYPE_STRING, description="Success message")},
                ),
            ),
            400: openapi.Response(
                description="Invalid input data",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        "error": openapi.Schema(type=openapi.TYPE_STRING, description="Error message"),
                        "details": openapi.Schema(type=openapi.TYPE_OBJECT, description="Validation errors"),
                    },
                ),
            ),
        },
        tags=["Authentication"],
    )
    def post(self, request):
        """
        Handle POST request for initiating password reset.

        Args:
            request: HTTP request containing the user's email.

        Returns:
            Response: JSON response with success or error message.
        """
        serializer = PasswordResetSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"error": INVALID_INPUT_ERROR_MESSAGE, "details": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        email = serializer.validated_data["email"]
        PasswordResetService.handle_password_reset_request(request, email)

        return Response(
            {"message": PASSWORD_RESET_REQUEST_MESSAGE},
            status=status.HTTP_200_OK,
        )


class PasswordResetView(View):
    """
    Django view for requesting a password reset via a form.

    This view:
    - Displays a form to collect the user's email.
    - If valid, sends a password reset email with a reset link.
    - Shows a success message regardless of whether the email exists in the system.
    """

    template_name = "authentication/password_reset_form.html"
    success_template_name = "authentication/password_reset_done.html"

    def get(self, request, *args, **kwargs):
        """Render the password reset request form."""
        form = PasswordResetRequestForm()
        return render(request, self.template_name, {"form": form, "title": _("Password Reset")})

    def post(self, request, *args, **kwargs):
        """Handle form submission for password reset request."""
        form = PasswordResetRequestForm(request.POST)

        if form.is_valid():
            email = form.cleaned_data["email"]
            PasswordResetService.handle_password_reset_request(request, email)
            return render(
                request,
                self.success_template_name,
                {"title": _("Password Reset Sent"), "message": PASSWORD_RESET_REQUEST_MESSAGE},
            )
        return render(request, self.template_name, {"form": form, "title": _("Password Reset")})


class PasswordResetConfirmView(View):
    """
    View to handle password reset confirmation.

    This view is responsible for:
    - Validating the reset token and user.
    - Displaying a form to set a new password.
    - Updating the user's password upon successful form submission.
    - Showing a success message once the password has been reset.
    """

    template_name = "authentication/password_reset_confirm.html"
    success_template_name = "authentication/password_reset_complete.html"

    def get_user(self, uidb64):
        """
        Retrieve the user based on the base64 encoded user ID.
        """
        try:
            uid = urlsafe_base64_decode(uidb64).decode()
            return User.objects.get(pk=uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return None

    def get(self, request, uidb64, token):
        """
        Handle GET request.
        If token is valid, display the password reset form.
        If token is invalid, show an error message.
        """
        user = self.get_user(uidb64)

        context = {'title': _("Reset Password"), "validlink": True}

        if user is not None and default_token_generator.check_token(user, token):
            form = SetPasswordForm(user)
            context["form"] = form
        else:
            context["validlink"] = False
        return render(request, self.template_name, context)

    def post(self, request, uidb64, token):
        """
        Handle POST request.
        Validate and save the new password.
        If successful, render a success template instead of the form.
        """
        user = self.get_user(uidb64)

        context = {'title': _("Reset Password"), "validlink": True}

        if user is None or not default_token_generator.check_token(user, token):
            context["validlink"] = False
            return render(request, self.template_name, context)

        form = SetPasswordForm(user, request.POST)
        if form.is_valid():
            form.save()
            # Force a reload of the user so the token is invalidated
            user.refresh_from_db()
            return render(request, self.success_template_name, {"title": _("Password reset complete")})

        context["form"] = form
        return render(request, self.template_name, context)


class ChangePasswordAPIView(APIView):
    """
    Change the password of the account logged in on the mobile app.

    Body: ``current_password`` and ``new_password`` (at least 8 characters with letters and
    digits, different from the current one). The token stays valid: the app keeps its session
    and its offline data.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary="Change my password",
        tags=['Authentication'],
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            required=["current_password", "new_password"],
            properties={
                "current_password": openapi.Schema(type=openapi.TYPE_STRING),
                "new_password": openapi.Schema(type=openapi.TYPE_STRING),
            },
        ),
        responses={200: "Password changed", 400: "Wrong current password or invalid new password"},
    )
    def post(self, request):
        current_password = request.data.get("current_password") or ""
        new_password = request.data.get("new_password") or ""
        user = request.user

        if not user.check_password(current_password):
            error = _("The current password is not correct.")
        elif not is_valid_password(new_password):
            error = PASSWORD_RULE_MESSAGE
        elif new_password == current_password:
            error = _("The new password must be different from the current one.")
        else:
            user.set_password(new_password)
            user.save(update_fields=["password"])
            return Response({"message": _("Your password has been changed.")}, status=status.HTTP_200_OK)
        return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)


class MobileProfileAPIView(APIView):
    """
    Profile of the account logged in on the mobile app.

    - ``account_type``: ``committee`` (CCGP, CLGP or national committee secretary: receives and
      processes issues) or ``facilitator`` (creates and follows issues only).
    - ``can_process_issues``: whether the account can accept, reject, resolve or escalate issues.
    - ``committee``: department and administrative level of a committee account, else ``null``.
    - ``location``: locations offered by the issue "location" step. ``mode`` is ``fixed``
      (single preselected region), ``list`` (choose one of ``regions``) or ``free`` (any region).

    Other accounts get a 403.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary="Mobile account profile",
        tags=['Authentication'],
        responses={403: openapi.Response(description="Account not allowed on the mobile app")},
    )
    def get(self, request):
        if get_mobile_account_type(request.user) is None:
            return Response({"error": MOBILE_ACCOUNT_NOT_ALLOWED_ERROR_MESSAGE}, status=status.HTTP_403_FORBIDDEN)
        return Response(build_mobile_profile(request.user), status=status.HTTP_200_OK)


class FacilitatorProfileAPIView(APIView):
    """
    API endpoint to retrieve the authenticated facilitator's profile information.

    Returns all facilitator fields including administrative_region details
    for users with an associated Facilitator profile.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary="Get Facilitator Profile Information",
        operation_description="""
        Retrieve the authenticated user's complete facilitator profile information.

        Returns all facilitator fields including administrative_region details.
        Only accessible to users with an associated Facilitator profile.
        """,
        responses={
            200: openapi.Response(
                description="Facilitator profile information retrieved successfully",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'id': openapi.Schema(type=openapi.TYPE_INTEGER, description='Facilitator ID', example=1),
                        'user': openapi.Schema(
                            type=openapi.TYPE_OBJECT,
                            description='Associated user information',
                            properties={
                                'id': openapi.Schema(type=openapi.TYPE_INTEGER, example=1),
                                'name': openapi.Schema(type=openapi.TYPE_STRING, example='John Doe'),
                            },
                        ),
                        'administrative_region': openapi.Schema(
                            type=openapi.TYPE_OBJECT,
                            properties={
                                'id': openapi.Schema(
                                    type=openapi.TYPE_INTEGER,
                                    example=2,
                                    description="Administrative region ID",
                                ),
                                'name': openapi.Schema(
                                    type=openapi.TYPE_STRING,
                                    example="ALIBORI",
                                    description="Administrative region name",
                                ),
                                'administrative_level': openapi.Schema(
                                    type=openapi.TYPE_INTEGER, example=5, description="Administrative level ID"
                                ),
                                'parent': openapi.Schema(
                                    type=openapi.TYPE_INTEGER,
                                    example=5,
                                    description="Administrative region parent ID",
                                ),
                            },
                            description="Administrative region information",
                        ),
                        'unique_region': openapi.Schema(
                            type=openapi.TYPE_BOOLEAN,
                            description='Indicates if the facilitator has a unique region',
                            example=True,
                        ),
                        'village_secretary': openapi.Schema(
                            type=openapi.TYPE_BOOLEAN,
                            description='Indicates if the facilitator is a village secretary',
                            example=False,
                        ),
                        'created_date': openapi.Schema(
                            type=openapi.TYPE_STRING,
                            format=openapi.FORMAT_DATETIME,
                            description='Profile creation timestamp',
                        ),
                        'updated_date': openapi.Schema(
                            type=openapi.TYPE_STRING,
                            format=openapi.FORMAT_DATETIME,
                            description='Profile last update timestamp',
                        ),
                    },
                ),
            ),
            401: openapi.Response(
                description="Unauthorized - Invalid or missing token",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'detail': openapi.Schema(
                            type=openapi.TYPE_STRING, description='Error message', example='Invalid token.'
                        ),
                    },
                ),
            ),
            404: openapi.Response(
                description="Not Found - User does not have a facilitator profile",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'error': openapi.Schema(
                            type=openapi.TYPE_STRING,
                            description='Error message',
                            example=FACILITATOR_NOT_FOUND_ERROR_MESSAGE,
                        ),
                    },
                ),
            ),
        },
        tags=['Facilitator'],
    )
    def get(self, request):
        """
        Handle GET request to retrieve facilitator profile information.

        Args:
            request: HTTP request object with authenticated user

        Returns:
            Response: JSON response with complete facilitator profile data or error message
        """
        user = request.user

        # Check if user has an associated Facilitator
        if not hasattr(user, 'facilitator'):
            return Response(
                {'error': FACILITATOR_NOT_FOUND_ERROR_MESSAGE},
                status=status.HTTP_404_NOT_FOUND,
            )

        facilitator = user.facilitator

        # Serialize the complete facilitator profile
        serializer = FacilitatorProfileSerializer(facilitator)

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )


class FacilitatorCredentialUpdateAPIView(APIView):
    """
    API endpoint to update password after facilitator's code validation.
    """

    authentication_classes = []

    @swagger_auto_schema(
        operation_summary="Update the user password after the facilitator's code validation",
        operation_description="""
        Update the user password after the facilitator's code validation
        """,
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            required=['username', 'code', 'password'],
            properties={
                'username': openapi.Schema(
                    type=openapi.TYPE_STRING,
                    format=openapi.FORMAT_PASSWORD,
                    description='Unique username for the account',
                    example='john.doe@example.com',
                ),
                'password': openapi.Schema(
                    type=openapi.TYPE_STRING,
                    format=openapi.FORMAT_PASSWORD,
                    description='Account password (must meet security requirements)',
                    example='SecurePassword123!',
                ),
                'code': openapi.Schema(
                    type=openapi.TYPE_STRING,
                    description='Facilitator code',
                    example='123456',
                ),
            },
        ),
        responses={
            204: openapi.Response(
                description="Facilitator password updated successfully",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'token': openapi.Schema(
                            type=openapi.TYPE_STRING, description="Authentication token for API requests"
                        ),
                        'user_id': openapi.Schema(
                            type=openapi.TYPE_INTEGER, description="Unique identifier for the authenticated user"
                        ),
                        'username': openapi.Schema(
                            type=openapi.TYPE_STRING, description="Username of the authenticated user"
                        ),
                        'message': openapi.Schema(type=openapi.TYPE_STRING, description="Success message"),
                    },
                ),
            ),
            401: openapi.Response(
                description="Unauthorized - Invalid or missing code",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'detail': openapi.Schema(
                            type=openapi.TYPE_STRING, description='Error message', example='Invalid code.'
                        ),
                    },
                ),
            ),
            404: openapi.Response(
                description="Not Found - User does not have a facilitator profile",
                schema=openapi.Schema(
                    type=openapi.TYPE_OBJECT,
                    properties={
                        'error': openapi.Schema(
                            type=openapi.TYPE_STRING,
                            description='Error message',
                            example=FACILITATOR_NOT_FOUND_ERROR_MESSAGE,
                        ),
                    },
                ),
            ),
        },
        tags=['Facilitator'],
    )
    def post(self, request):
        """
        Handle POST request to update password after facilitator's code is validated and returns
        an authentication token for subsequent API requests.

        Authentication is not required for this endpoint as it's used to obtain tokens.
        """
        response_data = request.data
        try:
            user = User.objects.get(username=response_data['username'])
        except User.DoesNotExist:
            user = None

        if user is not None and not user.is_active:
            return Response(
                {"error": INACTIVE_USER_ERROR_MESSAGE},
                status=status.HTTP_403_FORBIDDEN,
            )

        if user is None:
            return Response(
                {"error": LOGIN_ERROR_MESSAGE},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not hasattr(user, 'facilitator'):
            return Response(
                {'error': 'Incorrect authentication credentials.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        facilitator = user.facilitator

        if facilitator is None:
            return Response(
                {'error': FACILITATOR_NOT_FOUND_ERROR_MESSAGE},
                status=status.HTTP_404_NOT_FOUND,
            )

        if user.last_login is not None:
            return Response(
                {'error': 'User already registered.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        user_code = get_validation_code(user.email)
        if response_data['code'] != user_code:
            return Response(
                {'error': ('Incorrect authentication credentials.')},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        user.set_password(response_data['password'])
        user.last_login = user.last_seen = timezone.now()
        user.save(update_fields=['password', 'last_login', 'last_seen'])

        user = authenticate(username=response_data['username'], password=response_data['password'])
        token, _ = Token.objects.get_or_create(user=user)

        return Response(
            {
                "token": token.key,
                "user_id": user.id,
                "username": user.username,
                "message": LOGIN_SUCCESS_MESSAGE,
            },
            status=status.HTTP_200_OK,
        )


REMINDERS_KEPT_DAYS = 30
REMINDERS_MAX = 50


def _sender_label(user):
    """Who sent a reminder, as shown in the app: name and role (no contact detail)."""
    if user is None:
        return ""
    if user.is_superuser or getattr(user, "grm_owner", False):
        role = _("administrator")
    elif getattr(user, "grm_manager", False):
        role = _("GRM manager")
    elif getattr(user, "grm_supervisor", False):
        role = _("supervisor")
    else:
        role = ""
    return f"{user.name} ({role})" if role else user.name


class MobileRemindersAPIView(APIView):
    """
    Reminders sent to the logged-in mobile account from "Committee follow-up": the unread ones and
    those of the last 30 days (50 at most), newest first. POST ``{"ids": [...]}`` marks them read.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from datetime import timedelta

        from django.db.models import Q

        from authentication.models import MobileReminder

        since = timezone.now() - timedelta(days=REMINDERS_KEPT_DAYS)
        reminders = (
            MobileReminder.objects.filter(recipient=request.user)
            .filter(Q(read_at__isnull=True) | Q(created_at__gte=since))
            .select_related("sent_by")[:REMINDERS_MAX]
        )
        return Response(
            {
                "results": [
                    {
                        "id": r.id,
                        "message": r.message,
                        "sent_by": _sender_label(r.sent_by),
                        "created_at": r.created_at.isoformat(),
                        "read_at": r.read_at.isoformat() if r.read_at else None,
                    }
                    for r in reminders
                ]
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        from authentication.models import MobileReminder

        ids = [i for i in request.data.get("ids", []) if str(i).isdigit()] if isinstance(request.data, dict) else []
        updated = MobileReminder.objects.filter(recipient=request.user, id__in=ids, read_at__isnull=True).update(
            read_at=timezone.now()
        )
        if updated:
            request.user.update_last_activity()
        return Response({"read": updated}, status=status.HTTP_200_OK)
