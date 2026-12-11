import csv
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from events_program.models import Event
from users_teams.models import User
from sponsors_finance.models import (
    Budget,
    Expense,
    Partnership,
    Sponsor,
    SponsorshipPackage,
)
from sponsors_finance.services import calculate_event_finances


class EventFinancialSummaryTests(TestCase):
    def setUp(self):
        start = timezone.now() + timedelta(days=10)
        self.event = Event.objects.create(
            title="Finance test event",
            description="Event for finance tests",
            event_type=Event.EventType.OTHER,
            start_date=start,
            end_date=start + timedelta(days=1),
            registration_deadline=start - timedelta(days=1),
            capacity=10,
            location="Test venue",
        )

    def test_summary_handles_missing_budget_and_expenses(self):
        summary = calculate_event_finances(self.event)

        self.assertIsNone(summary.planned_budget)
        self.assertEqual(summary.total_expenses, Decimal("0.00"))
        self.assertIsNone(summary.remaining_budget)

    def test_summary_aggregates_expenses_dynamically(self):
        Budget.objects.create(event=self.event, planned_amount=Decimal("1000.00"))
        Expense.objects.create(
            event=self.event,
            category=Expense.Category.CATERING,
            amount=Decimal("125.50"),
            date=timezone.localdate(),
            description="Catering",
        )
        Expense.objects.create(
            event=self.event,
            category=Expense.Category.EQUIPMENT,
            amount=Decimal("74.50"),
            date=timezone.localdate(),
            description="Equipment",
        )

        summary = calculate_event_finances(self.event)

        self.assertEqual(summary.planned_budget, Decimal("1000.00"))
        self.assertEqual(summary.total_expenses, Decimal("200.00"))
        self.assertEqual(summary.remaining_budget, Decimal("800.00"))


class PartnershipValidationTests(TestCase):
    def setUp(self):
        start = timezone.now() + timedelta(days=10)
        self.event = Event.objects.create(
            title="Partnership test event",
            description="Event for partnership tests",
            event_type=Event.EventType.OTHER,
            start_date=start,
            end_date=start + timedelta(days=1),
            registration_deadline=start - timedelta(days=1),
            capacity=10,
            location="Test venue",
        )
        self.sponsor = Sponsor.objects.create(
            company_name="Test Sponsor",
            industry="Technology",
            email="sponsor@example.com",
            phone="+1 555 0100",
            address="1 Test Street",
            target_audience="Developers",
        )
        self.package = SponsorshipPackage.objects.create(
            package_name=SponsorshipPackage.PackageName.GOLD,
            description="Gold package",
            price=Decimal("500.00"),
            benefits=["Logo placement"],
        )

    def test_rejects_end_date_before_start_date(self):
        partnership = Partnership(
            sponsor=self.sponsor,
            event=self.event,
            package=self.package,
            amount=Decimal("400.00"),
            start_date=timezone.localdate(),
            end_date=timezone.localdate() - timedelta(days=1),
        )

        with self.assertRaises(ValidationError):
            partnership.full_clean()


class FinanceFrontendTests(TestCase):
    def setUp(self):
        start = timezone.now() + timedelta(days=10)
        self.event = Event.objects.create(
            title="Frontend finance event",
            description="Event for frontend tests",
            event_type=Event.EventType.OTHER,
            start_date=start,
            end_date=start + timedelta(days=1),
            registration_deadline=start - timedelta(days=1),
            capacity=10,
            location="Test venue",
        )
        self.sponsor = Sponsor.objects.create(
            company_name="Frontend Sponsor",
            industry="Technology",
            email="frontend@example.com",
            phone="+1 555 0100",
            address="1 Test Street",
            target_audience="Developers",
        )
        self.package = SponsorshipPackage.objects.create(
            package_name=SponsorshipPackage.PackageName.GOLD,
            description="Gold package",
            price=Decimal("500.00"),
            benefits=["Logo placement"],
        )
        self.partnership = Partnership.objects.create(
            sponsor=self.sponsor,
            event=self.event,
            package=self.package,
            amount=Decimal("425.00"),
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=30),
        )
        self.budget = Budget.objects.create(
            event=self.event,
            planned_amount=Decimal("1000.00"),
        )
        self.expense = Expense.objects.create(
            event=self.event,
            category=Expense.Category.CATERING,
            amount=Decimal("100.00"),
            date=timezone.localdate(),
            description="Catering",
        )
        self.sponsor_manager = User.objects.create_user(
            email="sponsor-manager@example.com",
            password="test-password",
            first_name="Sam",
            last_name="Sponsor",
            business_role=User.BusinessRole.SPONSOR_MANAGER,
        )
        self.client.force_login(self.sponsor_manager)

    def test_entity_crud_pages_render_with_existing_layout(self):
        entities = {
            "sponsors": self.sponsor,
            "sponsorship-packages": self.package,
            "partnerships": self.partnership,
            "budgets": self.budget,
            "expenses": self.expense,
        }
        for entity, item in entities.items():
            routes = (
                ("entity_list", [entity]),
                ("entity_create", [entity]),
                ("entity_detail", [entity, item.pk]),
                ("entity_update", [entity, item.pk]),
                ("entity_delete", [entity, item.pk]),
            )
            for name, args in routes:
                with self.subTest(entity=entity, route=name):
                    response = self.client.get(
                        reverse(f"sponsors_finance:{name}", args=args)
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, 'class="sponsors-nav"')

    def test_module_navigation_highlights_current_page_and_entity(self):
        home = self.client.get(reverse("sponsors_finance:home"))
        self.assertContains(home, 'aria-current="page"')

        expenses = self.client.get(
            reverse("sponsors_finance:entity_list", args=["expenses"])
        )
        self.assertContains(expenses, 'aria-current="location"')
        self.assertContains(expenses, ">Dépenses</a>")

    def test_sponsor_manager_can_create_sponsor(self):
        response = self.client.post(
            reverse("sponsors_finance:entity_create", args=["sponsors"]),
            {
                "company_name": "New Sponsor",
                "industry": "Arts",
                "email": "new@example.com",
                "phone": "+216 20 000 000",
                "address": "2 Test Street",
                "target_audience": "Artists",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Sponsor.objects.filter(company_name="New Sponsor").exists())

    def test_directors_are_read_only_and_organizers_cannot_access_finance(self):
        director = User.objects.create_user(
            email="director@example.com",
            password="test-password",
            first_name="Dana",
            last_name="Director",
            business_role=User.BusinessRole.DIRECTOR,
        )
        self.client.force_login(director)
        self.assertEqual(
            self.client.get(
                reverse("sponsors_finance:entity_list", args=["sponsors"])
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse("sponsors_finance:entity_create", args=["sponsors"])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("events_program:home")).status_code,
            200,
        )

        organizer = User.objects.create_user(
            email="organizer@example.com",
            password="test-password",
            first_name="Ollie",
            last_name="Organizer",
            business_role=User.BusinessRole.ORGANIZER,
        )
        self.client.force_login(organizer)
        self.assertEqual(
            self.client.get(
                reverse("sponsors_finance:entity_list", args=["sponsors"])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "sponsors_finance:entity_export",
                    args=["sponsors", "csv"],
                )
            ).status_code,
            403,
        )

    def test_sponsor_manager_is_scoped_to_finance_module(self):
        self.assertEqual(
            self.client.get(reverse("sponsors_finance:home")).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("events_program:home")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("users_teams:home")).status_code,
            403,
        )

    def test_partnership_filters_combine_and_sort_safely(self):
        highest_value = Partnership.objects.create(
            sponsor=self.sponsor,
            event=self.event,
            package=self.package,
            amount=Decimal("800.00"),
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=30),
        )
        response = self.client.get(
            reverse("sponsors_finance:entity_list", args=["partnerships"]),
            {
                "q": "Frontend",
                "sponsor": str(self.sponsor.pk),
                "event": str(self.event.pk),
                "package": str(self.package.pk),
                "status": Partnership.Status.PENDING,
                "start_date": timezone.localdate().isoformat(),
                "end_date": (timezone.localdate() + timedelta(days=30)).isoformat(),
                "sort": "amount",
                "order": "desc",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.count, 2)
        self.assertEqual(
            response.context["page_obj"].object_list[0],
            highest_value,
        )
        self.assertEqual(response.context["selected_order"], "desc")

    def test_expense_date_filters_and_invalid_sort_are_validated(self):
        matching = self.client.get(
            reverse("sponsors_finance:entity_list", args=["expenses"]),
            {
                "q": "Catering",
                "event": str(self.event.pk),
                "category": Expense.Category.CATERING,
                "date_from": timezone.localdate().isoformat(),
                "date_to": timezone.localdate().isoformat(),
                "sort": "not-a-field",
                "order": "desc",
            },
        )

        self.assertEqual(matching.status_code, 200)
        self.assertEqual(matching.context["page_obj"].paginator.count, 1)
        self.assertEqual(matching.context["selected_sort"], "date")

        invalid_date = self.client.get(
            reverse("sponsors_finance:entity_list", args=["expenses"]),
            {"date_from": "not-a-date"},
        )
        self.assertEqual(invalid_date.context["page_obj"].paginator.count, 0)
        self.assertEqual(
            self.client.get(
                reverse(
                    "sponsors_finance:entity_export",
                    args=["expenses", "csv"],
                ),
                {"date_from": "not-a-date"},
            ).status_code,
            400,
        )

    def test_package_type_and_price_sort_and_budget_event_sort_filters(self):
        silver = SponsorshipPackage.objects.create(
            package_name=SponsorshipPackage.PackageName.SILVER,
            description="Une option argentée complète",
            price=Decimal("300.00"),
            benefits=["Visibilité"],
        )
        bronze = SponsorshipPackage.objects.create(
            package_name=SponsorshipPackage.PackageName.BRONZE,
            description="Offre bronze",
            price=Decimal("100.00"),
            benefits=["Logo"],
        )
        platinum = SponsorshipPackage.objects.create(
            package_name=SponsorshipPackage.PackageName.PLATINUM,
            description="Offre premium",
            price=Decimal("700.00"),
            benefits=["Scène"],
        )
        package_match = self.client.get(
            reverse("sponsors_finance:entity_list", args=["sponsorship-packages"]),
            {"q": "argentée", "package_type": "Silver"},
        )
        self.assertEqual(package_match.context["page_obj"].object_list[0], silver)

        ascending = self.client.get(
            reverse("sponsors_finance:entity_list", args=["sponsorship-packages"]),
            {"sort": "price", "order": "asc"},
        )
        descending = self.client.get(
            reverse("sponsors_finance:entity_list", args=["sponsorship-packages"]),
            {"sort": "price", "order": "desc"},
        )
        self.assertEqual(ascending.context["page_obj"].object_list[0], bronze)
        self.assertEqual(descending.context["page_obj"].object_list[0], platinum)

        second_event = Event.objects.create(
            title="Second budget event",
            description="Second event for budget sorting",
            event_type=Event.EventType.OTHER,
            start_date=self.event.start_date + timedelta(days=5),
            end_date=self.event.end_date + timedelta(days=5),
            registration_deadline=self.event.registration_deadline + timedelta(days=5),
            capacity=20,
            location="Second venue",
        )
        second_budget = Budget.objects.create(
            event=second_event,
            planned_amount=Decimal("2000.00"),
        )
        budgets = self.client.get(
            reverse("sponsors_finance:entity_list", args=["budgets"]),
            {
                "q": "Second budget",
                "event": str(second_event.pk),
                "sort": "planned_amount",
                "order": "desc",
            },
        )
        self.assertEqual(budgets.context["page_obj"].object_list[0], second_budget)

    def test_expense_amount_sorts_in_both_directions(self):
        most_expensive = Expense.objects.create(
            event=self.event,
            category=Expense.Category.EQUIPMENT,
            amount=Decimal("300.00"),
            date=timezone.localdate() + timedelta(days=1),
            description="Equipment hire",
        )
        url = reverse("sponsors_finance:entity_list", args=["expenses"])
        ascending = self.client.get(url, {"sort": "amount", "order": "asc"})
        descending = self.client.get(url, {"sort": "amount", "order": "desc"})

        self.assertEqual(ascending.context["page_obj"].object_list[0], self.expense)
        self.assertEqual(
            descending.context["page_obj"].object_list[0],
            most_expensive,
        )

    def test_sponsor_search_filter_sort_and_pagination_preserve_filters(self):
        for index in range(21):
            Sponsor.objects.create(
                company_name=f"Technology Sponsor {index:02}",
                industry="Technology",
                email=f"technology-{index}@example.com",
                phone=f"+216 20 {index:06}",
                address="Tunis",
                target_audience="Music fans",
            )
        first_page = self.client.get(
            reverse("sponsors_finance:entity_list", args=["sponsors"]),
            {
                "q": "Technology Sponsor",
                "industry": "Technology",
                "sort": "company_name",
                "order": "asc",
            },
        )
        self.assertEqual(first_page.context["page_obj"].paginator.count, 21)
        self.assertEqual(first_page.context["page_obj"].number, 1)
        self.assertIn("industry=Technology", first_page.content.decode())
        self.assertIn("page=2", first_page.content.decode())

        second_page = self.client.get(
            reverse("sponsors_finance:entity_list", args=["sponsors"]),
            {
                "q": "Technology Sponsor",
                "industry": "Technology",
                "sort": "company_name",
                "order": "asc",
                "page": "2",
            },
        )
        self.assertEqual(second_page.context["page_obj"].number, 2)

    def test_csv_exports_include_bom_and_filtered_records_for_every_entity(self):
        filters = {
            "sponsors": {"q": "Frontend"},
            "sponsorship-packages": {"q": "Gold package"},
            "partnerships": {"q": "Frontend"},
            "expenses": {"q": "Catering"},
            "budgets": {"q": "Frontend"},
        }
        for entity, params in filters.items():
            with self.subTest(entity=entity):
                response = self.client.get(
                    reverse(
                        "sponsors_finance:entity_export",
                        args=[entity, "csv"],
                    ),
                    params,
                )
                content = b"".join(response.streaming_content)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(content.startswith(b"\xef\xbb\xbf"))
                rows = list(csv.reader(StringIO(content.decode("utf-8-sig"))))
                self.assertEqual(len(rows), 2)
                self.assertIn("attachment;", response["Content-Disposition"])

    def test_pdf_exports_are_real_pdfs_and_support_multiple_pages(self):
        for index in range(36):
            Sponsor.objects.create(
                company_name=f"Équipe partenaire {index:02}",
                industry="Arts",
                email=f"partner-{index}@example.com",
                phone=f"+216 20 {index:06}",
                address="Tunis",
                target_audience="Public",
            )
        response = self.client.get(
            reverse(
                "sponsors_finance:entity_export",
                args=["sponsors", "pdf"],
            ),
            {"q": "Équipe partenaire"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertIn(b"Page 2", response.content)

        for entity in (
            "sponsorship-packages",
            "partnerships",
            "expenses",
            "budgets",
        ):
            with self.subTest(entity=entity):
                export = self.client.get(
                    reverse(
                        "sponsors_finance:entity_export",
                        args=[entity, "pdf"],
                    )
                )
                self.assertEqual(export.status_code, 200)
                self.assertTrue(export.content.startswith(b"%PDF"))
