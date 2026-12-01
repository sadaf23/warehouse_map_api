from datetime import timedelta

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import User
from warehouse.models import DailyOccupancy, Location, Pallet, Shuttle, StockMovement

PASSWORD = "Sufficiently-Long-Pass-42"


def make_user(username, role):
    user = User(username=username, role=role)
    user.set_password(PASSWORD)
    user.save()
    return user


class BaseAPITest(TestCase):
    def setUp(self):
        self.admin = make_user("adm", User.Role.ADMIN)
        self.auditor = make_user("aud", User.Role.AUDITOR)
        self.tech = make_user("tec", User.Role.TECHNICIAN)
        Shuttle.objects.create(identifier="SHUTTLE-01", battery_percent=80)

    def client_for(self, user):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=user)[0].key}")
        return client

    def load(self, client, **overrides):
        payload = {
            "pallet_number": "PAL-1", "barcode": "BC-0001", "product_name": "Widgets",
            "quantity": 10, "destination": "B2",
        }
        payload.update(overrides)
        return client.post("/api/operations/load/", payload, format="json")


class AuthTests(BaseAPITest):
    def test_login_returns_token_and_role(self):
        res = APIClient().post("/api/auth/login/", {"username": "tec", "password": PASSWORD})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["user"]["role"], "technician")
        self.assertTrue(res.data["token"])

    def test_bad_password_rejected(self):
        res = APIClient().post("/api/auth/login/", {"username": "tec", "password": "wrong"})
        self.assertEqual(res.status_code, 401)

    def test_unauthenticated_requests_rejected(self):
        self.assertEqual(APIClient().get("/api/locations/").status_code, 401)

    def test_health_is_public(self):
        res = APIClient().get("/health/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["locations"], 25)


class MapTests(BaseAPITest):
    def test_grid_has_transfer_point_and_24_storage(self):
        res = self.client_for(self.auditor).get("/api/locations/")
        self.assertEqual(res.status_code, 200)
        locs = res.data["locations"]
        self.assertEqual(len(locs), 25)
        self.assertEqual([l["code"] for l in locs if l["kind"] == "transfer"], ["A1"])
        self.assertEqual(res.data["summary"], {"capacity": 24, "occupied": 0, "free": 24, "occupancy_percent": 0})


class PermissionTests(BaseAPITest):
    def test_auditor_cannot_load_or_unload(self):
        client = self.client_for(self.auditor)
        self.assertEqual(self.load(client).status_code, 403)
        res = client.post("/api/operations/unload/", {"location": "B2"}, format="json")
        self.assertEqual(res.status_code, 403)
        self.assertFalse(Pallet.objects.exists())

    def test_technician_cannot_view_dashboard_or_users(self):
        client = self.client_for(self.tech)
        self.assertEqual(client.get("/api/dashboard/").status_code, 403)
        self.assertEqual(client.get("/api/users/").status_code, 403)

    def test_auditor_cannot_manage_users(self):
        res = self.client_for(self.auditor).post(
            "/api/users/", {"username": "x1x", "password": PASSWORD, "role": "auditor"}
        )
        self.assertEqual(res.status_code, 403)

    def test_admin_can_do_everything(self):
        client = self.client_for(self.admin)
        self.assertEqual(self.load(client).status_code, 201)
        self.assertEqual(client.get("/api/dashboard/").status_code, 200)
        self.assertEqual(client.get("/api/users/").status_code, 200)

    def test_all_roles_can_view_shuttle(self):
        for user in (self.admin, self.auditor, self.tech):
            res = self.client_for(user).get("/api/shuttle/")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data["battery_percent"], 80)


class LoadUnloadTests(BaseAPITest):
    def test_load_then_unload_round_trip(self):
        client = self.client_for(self.tech)
        res = self.load(client, pallet_number=" pal-77 ")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["pallet_number"], "PAL-77")  # normalised
        self.assertEqual(res.data["location"], "B2")

        loc = client.get("/api/locations/B2/").data
        self.assertTrue(loc["occupied"])
        self.assertEqual(loc["pallet"]["loaded_by"], "tec")

        res = client.post("/api/operations/unload/", {"location": "B2", "pallet_id": loc["pallet"]["id"]}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "unloaded")
        self.assertFalse(client.get("/api/locations/B2/").data["occupied"])
        self.assertEqual(
            list(StockMovement.objects.order_by("id").values_list("kind", flat=True)), ["load", "unload"]
        )
        self.assertEqual(DailyOccupancy.objects.get(date=timezone.now().date()).occupied, 0)

    def test_cannot_load_into_occupied_location(self):
        client = self.client_for(self.tech)
        self.load(client)
        res = self.load(client, pallet_number="PAL-2", barcode="BC-0002")
        self.assertEqual(res.status_code, 409)
        self.assertIn("destination", res.data)

    def test_cannot_load_into_transfer_point(self):
        res = self.load(self.client_for(self.tech), destination="A1")
        self.assertEqual(res.status_code, 400)
        self.assertIn("destination", res.data)

    def test_duplicate_stored_pallet_number_and_barcode_rejected(self):
        client = self.client_for(self.tech)
        self.load(client)
        self.assertEqual(self.load(client, destination="C3", barcode="BC-0009").status_code, 409)
        self.assertEqual(self.load(client, destination="C3", pallet_number="PAL-9").status_code, 409)

    def test_pallet_number_reusable_after_unload(self):
        client = self.client_for(self.tech)
        self.load(client)
        client.post("/api/operations/unload/", {"location": "B2"}, format="json")
        self.assertEqual(self.load(client, destination="C3").status_code, 201)

    def test_validation_errors(self):
        client = self.client_for(self.tech)
        for field, value in [
            ("quantity", 0), ("quantity", 100_001), ("quantity", "abc"),
            ("destination", "F9"), ("pallet_number", "!!"), ("barcode", "a b"),
            ("product_name", "   "),
        ]:
            res = self.load(client, **{field: value})
            self.assertEqual(res.status_code, 400, (field, value))
            self.assertIn(field, res.data)
        self.assertFalse(Pallet.objects.exists())

    def test_unload_empty_location_conflicts(self):
        res = self.client_for(self.tech).post("/api/operations/unload/", {"location": "C3"}, format="json")
        self.assertEqual(res.status_code, 409)

    def test_unload_with_stale_pallet_id_refused(self):
        client = self.client_for(self.tech)
        first = self.load(client).data
        client.post("/api/operations/unload/", {"location": "B2"}, format="json")
        self.load(client, pallet_number="PAL-NEW", barcode="BC-NEW1")
        res = client.post("/api/operations/unload/", {"location": "B2", "pallet_id": first["id"]}, format="json")
        self.assertEqual(res.status_code, 409)
        self.assertTrue(Pallet.objects.filter(pallet_number="PAL-NEW", status="stored").exists())

    def test_operations_blocked_when_shuttle_offline(self):
        Shuttle.objects.update(status=Shuttle.Status.OFFLINE)
        res = self.load(self.client_for(self.tech))
        self.assertEqual(res.status_code, 409)
        self.assertFalse(Pallet.objects.exists())

    def test_database_enforces_one_pallet_per_location(self):
        b2 = Location.objects.get(code="B2")
        now = timezone.now()
        Pallet.objects.create(pallet_number="P1", barcode="B1", product_name="x", quantity=1, location=b2, loaded_at=now)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Pallet.objects.create(pallet_number="P2", barcode="B2", product_name="x", quantity=1, location=b2, loaded_at=now)


class UserAdminTests(BaseAPITest):
    def test_create_login_reset_and_remove_access(self):
        admin = self.client_for(self.admin)
        res = admin.post("/api/users/", {"username": "newtech", "password": PASSWORD, "role": "technician"})
        self.assertEqual(res.status_code, 201, res.data)
        uid = res.data["id"]
        login = APIClient().post("/api/auth/login/", {"username": "newtech", "password": PASSWORD})
        self.assertEqual(login.status_code, 200)
        token = login.data["token"]

        new_pw = "Another-Strong-Pass-77"
        self.assertEqual(admin.post(f"/api/users/{uid}/set-password/", {"password": new_pw}).status_code, 204)
        self.assertFalse(Token.objects.filter(key=token).exists())  # sessions revoked
        self.assertEqual(APIClient().post("/api/auth/login/", {"username": "newtech", "password": new_pw}).status_code, 200)

        self.assertEqual(admin.patch(f"/api/users/{uid}/", {"role": "auditor"}, format="json").data["role"], "auditor")
        self.assertEqual(admin.patch(f"/api/users/{uid}/", {"is_active": False}, format="json").status_code, 200)
        self.assertEqual(APIClient().post("/api/auth/login/", {"username": "newtech", "password": new_pw}).status_code, 401)

    def test_weak_password_and_admin_role_rejected(self):
        admin = self.client_for(self.admin)
        self.assertEqual(admin.post("/api/users/", {"username": "u1u", "password": "short", "role": "auditor"}).status_code, 400)
        self.assertEqual(admin.post("/api/users/", {"username": "u2u", "password": PASSWORD, "role": "admin"}).status_code, 400)

    def test_duplicate_username_rejected_case_insensitive(self):
        res = self.client_for(self.admin).post("/api/users/", {"username": "TEC", "password": PASSWORD, "role": "auditor"})
        self.assertEqual(res.status_code, 400)

    def test_admin_cannot_lock_out_self_or_modify_admins(self):
        admin = self.client_for(self.admin)
        self.assertEqual(admin.patch(f"/api/users/{self.admin.id}/", {"is_active": False}, format="json").status_code, 400)
        other = make_user("adm2", User.Role.ADMIN)
        self.assertEqual(admin.patch(f"/api/users/{other.id}/", {"is_active": False}, format="json").status_code, 403)


class DashboardTests(BaseAPITest):
    def test_history_has_seven_days_ending_today_with_live_value(self):
        today = timezone.now().date()
        DailyOccupancy.objects.create(date=today - timedelta(days=8), occupied=5, is_sample=True)
        DailyOccupancy.objects.create(date=today - timedelta(days=3), occupied=7, is_sample=True)
        self.load(self.client_for(self.tech))
        history = self.client_for(self.auditor).get("/api/dashboard/").data["history"]
        self.assertEqual(len(history), 7)
        self.assertEqual(history[-1]["date"], today.isoformat())
        self.assertEqual(history[-1]["occupied"], 1)
        self.assertEqual(history[-1]["source"], "live")
        self.assertEqual(history[0]["occupied"], 5)  # carried forward from before window
        self.assertEqual(history[0]["source"], "carried_forward")
        self.assertEqual(history[3]["occupied"], 7)
        self.assertEqual(history[3]["free"], 17)


class SeedTests(TestCase):
    def test_seed_is_idempotent_and_reads_env(self):
        env = {
            "EVAL_ADMIN_USERNAME": "demo_admin", "EVAL_ADMIN_PASSWORD": "Admin-Pass-123456",
            "EVAL_AUDITOR_USERNAME": "demo_auditor", "EVAL_AUDITOR_PASSWORD": "Auditor-Pass-123456",
            "EVAL_TECHNICIAN_USERNAME": "demo_technician", "EVAL_TECHNICIAN_PASSWORD": "Tech-Pass-1234567",
        }
        from unittest import mock

        with mock.patch.dict("os.environ", env):
            call_command("seed_demo", stdout=open("/dev/null", "w"), stderr=open("/dev/null", "w"))
            call_command("seed_demo", stdout=open("/dev/null", "w"), stderr=open("/dev/null", "w"))
        self.assertEqual(User.objects.count(), 3)
        self.assertEqual(User.objects.get(username="demo_auditor").role, "auditor")
        self.assertTrue(User.objects.get(username="demo_technician").check_password("Tech-Pass-1234567"))
        self.assertEqual(Pallet.objects.filter(status="stored").count(), 9)
        self.assertEqual(Shuttle.objects.count(), 1)
        self.assertEqual(DailyOccupancy.objects.filter(is_sample=True).count(), 6)
