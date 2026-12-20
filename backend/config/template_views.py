from functools import wraps
import time

from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.csrf import ensure_csrf_cookie

from lockers.models import UserAccount


ADMIN_NAVIGATION = [
    {"path": "/admin/dashboard", "label": "Overview", "icon": "O"},
    {"path": "/admin/students", "label": "Students", "icon": "S"},
    {"path": "/admin/lockers", "label": "Lockers & Sensors", "icon": "L"},
    {"path": "/admin/3d-view", "label": "3D View", "icon": "V"},
    {"path": "/admin/live-sensors", "label": "Live Sensors Monitoring", "icon": "T"},
    {"path": "/admin/parcels", "label": "Parcels", "icon": "P"},
    {"path": "/admin/alerts", "label": "Alerts", "icon": "A"},
    {"path": "/admin/analytics", "label": "Analytics", "icon": "N"},
    {"path": "/admin/history", "label": "History", "icon": "H"},
    {"path": "/admin/settings", "label": "Settings", "icon": "S"},
]
STUDENT_NAVIGATION = [
    {"path": "/student/dashboard", "label": "Overview", "icon": "O"},
    {"path": "/student/parcels", "label": "My parcels", "icon": "P"},
    {"path": "/student/collection", "label": "Collection", "icon": "C"},
    {"path": "/student/history", "label": "History", "icon": "H"},
    {"path": "/student/settings", "label": "Account", "icon": "A"},
]


def home(request):
    return redirect("login")


@ensure_csrf_cookie
def login(request):
    return render(request, "auth/login.html")


def student_registration(request):
    return render(request, "auth/student_registration.html")


def admin_registration_redirect(request):
    return redirect("/login?role=admin")


def password_recovery(request, role):
    normalized_role = role.upper()
    if normalized_role not in {"ADMIN", "STUDENT"}:
        raise Http404
    return render(request, "auth/password_recovery.html", {"role": normalized_role})


def access_denied(request):
    return render(request, "auth/access_denied.html")


def access_expired(request, role):
    normalized_role = role.upper()
    if normalized_role not in {"ADMIN", "STUDENT"}:
        raise Http404
    return render(request, "auth/access_expired.html", {"role": normalized_role})


def admin_dashboard(request):
    return render(
        request,
        "admin/dashboard.html",
        {
            "page": "admin-dashboard",
            "required_role": "ADMIN",
            "navigation": _navigation(ADMIN_NAVIGATION, "/admin/dashboard"),
        },
    )


def admin_settings(request):
    return render(
        request,
        "admin/settings.html",
        {
            "page": "admin-settings",
            "required_role": "ADMIN",
            "navigation": _navigation(ADMIN_NAVIGATION, "/admin/settings"),
        },
    )


def admin_live_sensors(request):
    return render(
        request,
        "admin/live_sensors.html",
        {
            "page": "admin-live-sensors",
            "required_role": "ADMIN",
            "navigation": _navigation(ADMIN_NAVIGATION, "/admin/live-sensors"),
        },
    )


def admin_sensors_redirect(request):
    return redirect("/admin/lockers")


def student_dashboard(request):
    return render(
        request,
        "student/dashboard.html",
        {
            "page": "student-dashboard",
            "required_role": "STUDENT",
            "navigation": _navigation(STUDENT_NAVIGATION, "/student/dashboard"),
        },
    )


def admin_students(request):
    return _render_portal_page(
        request, "ADMIN", "admin-students", "Student Management",
        "Registration statistics, student lookup, and controlled name correction.",
        "/admin/students",
    )


def admin_lockers(request):
    return _render_portal_page(
        request, "ADMIN", "admin-lockers", "Locker & Sensors Management",
        "Locker availability, persisted sensor readings, and health controls.",
        "/admin/lockers",
    )


def admin_3d_view(request):
    return render(
        request,
        "admin/3d_view.html",
        {
            "page": "admin-3d-view",
            "required_role": "ADMIN",
            "navigation": _navigation(ADMIN_NAVIGATION, "/admin/3d-view"),
        },
    )


def admin_parcels(request):
    return _render_portal_page(
        request, "ADMIN", "admin-parcels", "Parcel Operations",
        "Register parcels, allocate lockers, and confirm placement or collection.",
        "/admin/parcels",
    )


def admin_alerts(request):
    return _render_portal_page(
        request, "ADMIN", "admin-alerts", "Alerts",
        "Locker sensor health, door status, and parcel-security notifications.",
        "/admin/alerts",
    )


def admin_analytics(request):
    return _render_portal_page(
        request, "ADMIN", "admin-analytics", "Analytics",
        "Live parcel and locker operational data.",
        "/admin/analytics",
    )


def admin_history(request):
    return _render_portal_page(
        request, "ADMIN", "admin-history", "Collection History",
        "Verified parcel collections from the backend.",
        "/admin/history",
    )


def admin_activity(request):
    return _render_portal_page(
        request, "ADMIN", "admin-activity", "Recent Activity",
        "Recent locker and parcel operations recorded by the backend.",
        "/admin/activity",
    )


def student_parcels(request):
    return _render_portal_page(
        request, "STUDENT", "student-parcels", "My Parcels",
        "Register a parcel and track its locker allocation and collection.",
        "/student/parcels",
    )


def student_collection(request):
    return _render_portal_page(
        request, "STUDENT", "student-collection", "Collect Parcel",
        "Complete the verified collection workflow for an eligible parcel.",
        "/student/collection",
    )


def student_history(request):
    return _render_portal_page(
        request, "STUDENT", "student-history", "Collection History",
        "Your collected and cancelled parcels.",
        "/student/history",
    )


def student_settings(request):
    return _render_portal_page(
        request, "STUDENT", "student-settings", "Account Settings",
        "View your fixed student profile and change your password.",
        "/student/settings",
    )


def _render_portal_page(request, role, page, title, subtitle, active_path):
    navigation = ADMIN_NAVIGATION if role == "ADMIN" else STUDENT_NAVIGATION
    return render(
        request,
        "portal/data_page.html",
        {
            "page": page,
            "required_role": role,
            "navigation": _navigation(navigation, active_path),
            "page_title": title,
            "page_subtitle": subtitle,
        },
    )


def _navigation(links, active_path):
    return [
        {**link, "active": link["path"] == active_path}
        for link in links
    ]


def portal_role_required(role, *, allow_must_change=False):
    def decorate(view):
        @wraps(view)
        def guarded(request, *args, **kwargs):
            user_id = request.session.get("user_id")
            if user_id is None:
                return redirect(f"/login?role={role.lower()}")
            user = (
                UserAccount.objects.filter(pk=user_id, active=True)
                .only(
                    "pk",
                    "name",
                    "role",
                    "auth_token_version",
                    "must_change_password",
                    "must_change_security_code",
                )
                .first()
            )
            if user is None:
                request.session.flush()
                return redirect(f"/login?role={role.lower()}")
            if (
                user.role != role
                or request.session.get("role") != role
                or request.session.get("auth_token_version") != user.auth_token_version
            ):
                request.session.flush()
                return redirect("/access-denied")
            if request.session.get("expires_at", 0) <= int(time.time()):
                request.session.flush()
                return redirect(f"/access-expired/{role.lower()}")
            if (
                role == "ADMIN"
                and (user.must_change_password or user.must_change_security_code)
                and not allow_must_change
            ):
                return redirect("/admin/settings")
            request.portal_user = user
            return view(request, *args, **kwargs)

        return guarded

    return decorate


admin_dashboard = portal_role_required("ADMIN")(admin_dashboard)
admin_settings = portal_role_required("ADMIN", allow_must_change=True)(admin_settings)
admin_live_sensors = portal_role_required("ADMIN")(admin_live_sensors)
admin_sensors_redirect = portal_role_required("ADMIN")(admin_sensors_redirect)
student_dashboard = portal_role_required("STUDENT")(student_dashboard)
admin_students = portal_role_required("ADMIN")(admin_students)
admin_lockers = portal_role_required("ADMIN")(admin_lockers)
admin_3d_view = portal_role_required("ADMIN")(admin_3d_view)
admin_parcels = portal_role_required("ADMIN")(admin_parcels)
admin_alerts = portal_role_required("ADMIN")(admin_alerts)
admin_analytics = portal_role_required("ADMIN")(admin_analytics)
admin_history = portal_role_required("ADMIN")(admin_history)
admin_activity = portal_role_required("ADMIN")(admin_activity)
student_parcels = portal_role_required("STUDENT")(student_parcels)
student_collection = portal_role_required("STUDENT")(student_collection)
student_history = portal_role_required("STUDENT")(student_history)
student_settings = portal_role_required("STUDENT")(student_settings)
