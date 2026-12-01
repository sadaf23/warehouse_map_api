from django.contrib.auth import password_validation
from rest_framework import serializers

from .models import User

# Admins manage auditor/technician accounts through the API. Admin accounts are
# provisioned by the seed command / createsuperuser so an admin cannot lock the
# organisation out or escalate another account by mistake.
MANAGED_ROLES = (User.Role.AUDITOR, User.Role.TECHNICIAN)


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ("id", "username", "role", "is_active", "date_joined", "last_login")
        read_only_fields = fields


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150, trim_whitespace=True)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


def _validate_new_password(password: str, user: User | None) -> str:
    password_validation.validate_password(password, user=user)
    if any(ch.isspace() for ch in password):
        raise serializers.ValidationError("Password must not contain whitespace.")
    return password


class UserCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, max_length=128, trim_whitespace=False)
    role = serializers.ChoiceField(choices=MANAGED_ROLES)
    username = serializers.RegexField(
        r"^[A-Za-z0-9_.-]{3,150}$",
        max_length=150,
        error_messages={
            "invalid": "Use 3-150 letters, digits, dots, dashes or underscores."
        },
    )

    class Meta:
        model = User
        fields = ("id", "username", "password", "role")

    def validate_username(self, value: str) -> str:
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("A user with this username already exists.")
        return value

    def validate(self, attrs):
        candidate = User(username=attrs["username"], role=attrs["role"])
        try:
            _validate_new_password(attrs["password"], candidate)
        except Exception as exc:  # django ValidationError -> DRF error
            messages = getattr(exc, "messages", None) or getattr(exc, "detail", [str(exc)])
            raise serializers.ValidationError({"password": list(messages)})
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        return user


class UserUpdateSerializer(serializers.ModelSerializer):
    role = serializers.ChoiceField(choices=MANAGED_ROLES, required=False)
    is_active = serializers.BooleanField(required=False)

    class Meta:
        model = User
        fields = ("role", "is_active")


class SetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(max_length=128, trim_whitespace=False)

    def validate_password(self, value: str) -> str:
        try:
            return _validate_new_password(value, self.context.get("user"))
        except serializers.ValidationError:
            raise
        except Exception as exc:
            raise serializers.ValidationError(list(getattr(exc, "messages", [str(exc)])))
