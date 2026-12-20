from rest_framework import serializers


class AdminRegistrationSerializer(serializers.Serializer):
    fullName = serializers.CharField(max_length=255, trim_whitespace=False)
    email = serializers.EmailField(max_length=255, trim_whitespace=False)
    password = serializers.CharField(min_length=12, trim_whitespace=False)
    confirmPassword = serializers.CharField(trim_whitespace=False)
    securityCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)


class StudentRegistrationSerializer(serializers.Serializer):
    fullName = serializers.RegexField(
        r"^[A-Za-z]+(?: [A-Za-z]+)*$", max_length=255, trim_whitespace=False
    )
    srNumber = serializers.RegexField(r"^UP[0-9]{6}$", max_length=8, trim_whitespace=False)
    username = serializers.RegexField(r"^[a-z]+$", max_length=255, trim_whitespace=False)
    branch = serializers.CharField(max_length=255, trim_whitespace=False)
    password = serializers.CharField(min_length=8, trim_whitespace=False)
    confirmPassword = serializers.CharField(trim_whitespace=False)


class LoginPrepareSerializer(serializers.Serializer):
    email = serializers.CharField(max_length=255, trim_whitespace=False)
    password = serializers.CharField(trim_whitespace=False)
    role = serializers.CharField(max_length=20, trim_whitespace=False)


class LegacyLoginSerializer(LoginPrepareSerializer):
    captchaChallengeId = serializers.CharField(max_length=64, required=False)
    captchaCode = serializers.RegexField(r"^[0-9]{6}$", required=False, trim_whitespace=False)


class LoginVerifySerializer(serializers.Serializer):
    credentialChallengeId = serializers.CharField(max_length=64)
    captchaChallengeId = serializers.CharField(max_length=64)
    captchaCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)


class AdminChallengeSerializer(serializers.Serializer):
    challengeId = serializers.CharField(max_length=64)
    securityCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)


class LoginCaptchaSerializer(serializers.Serializer):
    challengeId = serializers.CharField(max_length=64)
    captchaCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)


class PasswordResetStartSerializer(serializers.Serializer):
    identifier = serializers.CharField(max_length=255, trim_whitespace=False)
    role = serializers.CharField(max_length=20, trim_whitespace=False)


class PasswordResetSerializer(serializers.Serializer):
    challengeId = serializers.CharField(max_length=64)
    code = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)


class PasswordResetCompleteSerializer(serializers.Serializer):
    challengeId = serializers.CharField(max_length=64)
    newPassword = serializers.CharField(min_length=8, trim_whitespace=False)
    confirmPassword = serializers.CharField(trim_whitespace=False)


class StudentPasswordChangeSerializer(serializers.Serializer):
    currentPassword = serializers.CharField(trim_whitespace=False)
    newPassword = serializers.CharField(min_length=8, trim_whitespace=False)
    confirmPassword = serializers.CharField(trim_whitespace=False)
    captchaChallengeId = serializers.CharField(max_length=64)
    captchaCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)


class AdminSecurityCodeChangeSerializer(serializers.Serializer):
    password = serializers.CharField(trim_whitespace=False)
    currentCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)
    newCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)
    confirmNewCode = serializers.CharField(trim_whitespace=False)
    captchaChallengeId = serializers.CharField(max_length=64)
    captchaCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)


class AdminPasswordChangeSerializer(serializers.Serializer):
    currentPassword = serializers.CharField(trim_whitespace=False)
    securityCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)
    newPassword = serializers.CharField(min_length=8, trim_whitespace=False)
    confirmPassword = serializers.CharField(trim_whitespace=False)
    captchaChallengeId = serializers.CharField(max_length=64)
    captchaCode = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False)


class StudentNameSerializer(serializers.Serializer):
    name = serializers.RegexField(r"^[A-Za-z]+(?: [A-Za-z]+)*$", max_length=255)
