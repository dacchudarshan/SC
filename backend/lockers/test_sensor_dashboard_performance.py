from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from lockers.auth_views import (
    ADMIN_EMAIL,
    AdminStudentStatisticsView,
    _ensure_configured_admin,
)
from lockers.models import Parcel, UserAccount
from lockers.parcel_views import (
    ParcelListCreateView,
    StudentParcelListCreateView,
    _parcel_response,
)
from lockers.views import SensorDashboardView


class AdminProvisioningQueryTests(SimpleTestCase):
    def test_existing_admin_configuration_uses_one_email_query(self):
        administrators = MagicMock()
        administrators.values_list.return_value = [ADMIN_EMAIL]

        with patch(
            "lockers.auth_views.UserAccount.objects.filter",
            return_value=administrators,
        ) as filter_administrators:
            result = _ensure_configured_admin()

        filter_administrators.assert_called_once_with(role=UserAccount.Role.ADMIN)
        administrators.values_list.assert_called_once_with("email", flat=True)
        administrators.exists.assert_not_called()
        administrators.count.assert_not_called()
        self.assertIsNone(result)


class SensorDashboardQueryTests(SimpleTestCase):
    def test_dashboard_uses_one_aggregate_and_preserves_response_fields(self):
        aggregate = {
            "total": 5,
            "healthy": 3,
            "unhealthy": 1,
            "open_doors": 2,
            "closed_doors": 3,
            "available": 2,
            "occupied": 1,
            "stale": 4,
        }
        queryset = MagicMock()
        queryset.aggregate.return_value = aggregate
        request = APIRequestFactory().get(
            "/api/sensors/dashboard/",
            {"stale_seconds": "45"},
        )
        force_authenticate(request, user=SimpleNamespace(is_authenticated=True))

        with patch(
            "lockers.views.Locker.objects.filter",
            return_value=queryset,
        ) as filter_lockers:
            response = SensorDashboardView.as_view()(request)

        filter_lockers.assert_called_once()
        queryset.aggregate.assert_called_once()
        self.assertEqual(
            {
                key: response.data[key]
                for key in (
                    "total",
                    "healthySensors",
                    "unhealthySensors",
                    "openDoors",
                    "closedDoors",
                    "available",
                    "occupied",
                    "stale",
                    "disconnected",
                    "connection",
                )
            },
            {
                "total": 5,
                "healthySensors": 3,
                "unhealthySensors": 1,
                "openDoors": 2,
                "closedDoors": 3,
                "available": 2,
                "occupied": 1,
                "stale": 4,
                "disconnected": 4,
                "connection": "CONNECTED",
            },
        )


class AdminStudentStatisticsQueryTests(SimpleTestCase):
    def test_statistics_aggregates_counts_and_groups_branches(self):
        students = MagicMock()
        students.aggregate.return_value = {
            "student_total": 3,
            "active_total": 2,
            "inactive_total": 1,
        }
        students.values.return_value.annotate.return_value.values_list.return_value = [
            ("MSc", 1),
            ("M.Sc — All Specializations", 2),
        ]
        students.order_by.return_value = [
            SimpleNamespace(
                name="Example Student",
                sr_number="UP123456",
                email="student@example.test",
                branch="MSc",
                registration_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
                active=True,
            )
        ]
        request = APIRequestFactory().get("/api/admin/students/statistics")
        force_authenticate(
            request,
            user=SimpleNamespace(
                is_authenticated=True,
                role=UserAccount.Role.ADMIN,
            ),
        )

        with patch(
            "lockers.auth_views.UserAccount.objects.filter",
            return_value=students,
        ) as filter_students:
            response = AdminStudentStatisticsView.as_view()(request)

        filter_students.assert_called_once_with(role=UserAccount.Role.STUDENT)
        students.aggregate.assert_called_once()
        students.values.assert_called_once_with("branch")
        students.count.assert_not_called()
        students.filter.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 3)
        self.assertEqual(response.data["active"], 2)
        self.assertEqual(response.data["inactive"], 1)
        self.assertEqual(response.data["branches"], {"MSc": 3})


class ParcelOtpPrefetchTests(SimpleTestCase):
    def _assert_prefetched(self, view_class, role, path):
        parcel = SimpleNamespace(status=Parcel.Status.PENDING, locker=None)
        queryset = MagicMock()
        queryset.select_related.return_value = queryset
        queryset.filter.return_value = queryset
        queryset.prefetch_related.return_value = queryset
        queryset.order_by.return_value = [parcel]
        request = APIRequestFactory().get(path)
        force_authenticate(
            request,
            user=SimpleNamespace(
                pk=1,
                is_authenticated=True,
                role=role,
            ),
        )

        with (
            patch(
                "lockers.parcel_views.Parcel.objects.select_related",
                return_value=queryset,
            ),
            patch(
                "lockers.parcel_views._parcel_response",
                return_value={"id": 1},
            ),
        ):
            response = view_class.as_view()(request)

        self.assertEqual(response.status_code, 200)
        queryset.prefetch_related.assert_called_once()
        prefetch = queryset.prefetch_related.call_args.args[0]
        self.assertEqual(prefetch.prefetch_through, "otp")
        self.assertEqual(prefetch.to_attr, "_otp_cache")

    def test_admin_and_student_parcel_lists_prefetch_otps(self):
        self._assert_prefetched(
            ParcelListCreateView,
            UserAccount.Role.ADMIN,
            "/api/parcels",
        )
        self._assert_prefetched(
            StudentParcelListCreateView,
            UserAccount.Role.STUDENT,
            "/api/student/parcels",
        )

    def test_prefetched_missing_otp_does_not_trigger_one_lookup_per_parcel(self):
        parcel = SimpleNamespace(
            pk=1,
            _otp_cache=None,
            status=Parcel.Status.PENDING,
            locker=None,
            student=SimpleNamespace(email="student@example.test", sr_number="UP123456"),
            tracking_code="PCL-EXAMPLE",
            parcel_name=None,
            recipient_name="Example Student",
            allocation_mode=None,
            created_at=None,
            allocated_at=None,
            ready_at=None,
            collection_opened_at=None,
            door_closed_at=None,
            collected_at=None,
            collection_mode=None,
            simulated_door_open=False,
            collection_session_expires_at=None,
            cancelled_at=None,
            cancellation_reason=None,
        )

        with patch("lockers.parcel_views.ParcelOtp.objects.filter") as find_otp:
            response = _parcel_response(parcel)

        find_otp.assert_not_called()
        self.assertEqual(response["otpState"], "NOT_ISSUED")
