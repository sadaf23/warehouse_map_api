from django.contrib.auth import authenticate
from django.db import transaction
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .models import User
from .permissions import IsAdmin
from .serializers import (
    LoginSerializer,
    SetPasswordSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)


class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes: list = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # ModelBackend rejects inactive users, so removed users cannot log in.
        user = authenticate(
            request,
            username=serializer.validated_data["username"],
            password=serializer.validated_data["password"],
        )
        if user is None:
            return Response(
                {"detail": "Invalid username or password."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        token, _ = Token.objects.get_or_create(user=user)
        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])
        return Response({"token": token.key, "user": UserSerializer(user).data})


class LogoutView(APIView):
    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    def get(self, request):
        return Response(UserSerializer(request.user).data)


class UserListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAdmin]
    queryset = User.objects.all().order_by("username")
    pagination_class = None

    def get_serializer_class(self):
        return UserCreateSerializer if self.request.method == "POST" else UserSerializer

    def create(self, request, *args, **kwargs):
        serializer = UserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


def _guard_managed_target(request, target: User):
    """Admins may only change non-admin accounts, and never their own."""
    if target.pk == request.user.pk:
        return Response(
            {"detail": "You cannot change your own role, access or password here."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if target.role == User.Role.ADMIN:
        return Response(
            {"detail": "Admin accounts cannot be modified through the API."},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


class UserDetailView(APIView):
    permission_classes = [IsAdmin]

    def get_object(self, pk) -> User:
        return generics.get_object_or_404(User, pk=pk)

    def get(self, request, pk):
        return Response(UserSerializer(self.get_object(pk)).data)

    def patch(self, request, pk):
        target = self.get_object(pk)
        if (blocked := _guard_managed_target(request, target)) is not None:
            return blocked
        serializer = UserUpdateSerializer(target, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            serializer.save()
            if serializer.validated_data.get("is_active") is False:
                # Removing access revokes existing sessions immediately.
                Token.objects.filter(user=target).delete()
        return Response(UserSerializer(target).data)


class SetPasswordView(APIView):
    permission_classes = [IsAdmin]

    def post(self, request, pk):
        target = generics.get_object_or_404(User, pk=pk)
        if (blocked := _guard_managed_target(request, target)) is not None:
            return blocked
        serializer = SetPasswordSerializer(data=request.data, context={"user": target})
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            target.set_password(serializer.validated_data["password"])
            target.save(update_fields=["password"])
            # A reset password should invalidate sessions created with the old one.
            Token.objects.filter(user=target).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
