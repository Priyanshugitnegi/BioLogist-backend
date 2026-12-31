
import os
from decimal import Decimal, InvalidOperation

import pandas as pd

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from biologist_app.models import (
    Category,
    SubCategory,
    Product,
    ProductVariant,
)


class Command(BaseCommand):
    help = "Synchronize database with the Excel product catalogue."

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, type=str)
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply changes. Without this flag, only preview changes.",
        )

    def handle(self, *args, **options):
        file_path = options["file"]
        apply_changes = options["apply"]

        if not os.path.exists(file_path):
            raise CommandError(f"Excel file not found: {file_path}")

        df = pd.read_excel(file_path)

        df.columns = (
            df.columns.str.strip()
            .str.lower()
            .str.replace(" ", "_")
        )

        required = {
            "catalog_no",
            "product_name",
            "category",
            "subcategory",
            "quantity",
            "price",
        }

        missing = required - set(df.columns)

        if missing:
            raise CommandError(
                f"Missing Excel columns: {sorted(missing)}"
            )

        required_fields = [
            "catalog_no",
            "product_name",
            "category",
            "subcategory",
            "quantity",
        ]

        if df[required_fields].isna().any().any():
            raise CommandError(
                "Required Excel fields contain blank values."
            )

        def clean(value):
            return str(value).strip()

        def clean_price(value):
            if pd.isna(value):
                return None

            value = clean(value).lower()

            if value in {"por", "p.o.r", "n/a", "na", "nan", ""}:
                return None

            try:
                return Decimal(value.replace(",", ""))
            except (InvalidOperation, ValueError):
                raise CommandError(
                    f"Invalid price in Excel: {value}"
                )

        records = []

        for row in df.to_dict("records"):
            category_name = clean(row["category"])

            if category_name == "Othar":
                category_name = "Other"

            records.append({
                "catalog_no": clean(row["catalog_no"]),
                "product_name": clean(row["product_name"]),
                "category": category_name,
                "subcategory": clean(row["subcategory"]),
                "quantity": clean(row["quantity"]),
                "price": clean_price(row["price"]),
            })

        codes = [r["catalog_no"] for r in records]

        if len(codes) != len(set(codes)):
            raise CommandError(
                "Duplicate catalog numbers found in Excel."
            )

        expected_categories = {
            r["category"] for r in records
        }

        expected_pairs = {
            (r["category"], r["subcategory"])
            for r in records
        }

        # Products are identified by name + category + subcategory.
        product_groups = {}

        for r in records:
            key = (
                r["product_name"],
                r["category"],
                r["subcategory"],
            )
            product_groups.setdefault(key, []).append(r)

        if (
            len(expected_categories) != 8
            or len(expected_pairs) != 24
        ):
            raise CommandError(
                "Unexpected catalogue structure: "
                f"{len(expected_categories)} categories, "
                f"{len(expected_pairs)} subcategories."
            )

        variants = {
            v.catalog_number: v
            for v in ProductVariant.objects.select_related(
                "product",
                "product__category",
                "product__subcategory",
            )
        }

        missing_codes = set(codes) - set(variants)

        if missing_codes:
            raise CommandError(
                f"{len(missing_codes)} Excel catalog numbers are "
                "missing from the database. No changes made. "
                f"Examples: {list(missing_codes)[:10]}"
            )

        # Validate existing product and category relationships.
        for r in records:
            variant = variants[r["catalog_no"]]
            expected_category = r["category"]
            existing_category = variant.product.category.name

            if expected_category == "Other":
                valid_category = existing_category in {"Othar", "Other"}
            else:
                valid_category = existing_category == expected_category

            if (
                variant.product.name != r["product_name"]
                or not valid_category
            ):
                raise CommandError(
                    f"Product/category mismatch for "
                    f"{r['catalog_no']}. No changes made."
                )

        # Determine how many existing products are reusable.
        existing_product_ids = set(
            Product.objects.values_list("id", flat=True)
        )

        reusable_ids = set()

        for key, group_records in product_groups.items():
            name, category_name, subcategory_name = key

            for r in group_records:
                product = variants[r["catalog_no"]].product

                if (
                    product.subcategory
                    and product.subcategory.name == subcategory_name
                ):
                    reusable_ids.add(product.id)
                    break

        expected_product_count = len(product_groups)
        extra_product_count = (
            Product.objects.count() - len(reusable_ids)
        )

        extra_variant_count = (
            ProductVariant.objects
            .exclude(catalog_number__in=codes)
            .count()
        )

        old_categories = list(
            Category.objects
            .exclude(name__in=expected_categories)
            .values_list("name", flat=True)
        )

        old_subcategories = (
            SubCategory.objects
            .exclude(category__name__in=expected_categories)
            .count()
        )

        print("\nEXCEL CATALOGUE SYNC PREVIEW")
        print("----------------------------")
        print("Excel rows:", len(records))
        print("Categories to retain:", len(expected_categories))
        print("Subcategories to retain:", len(expected_pairs))
        print("Products to retain:", expected_product_count)
        print("Variants to retain:", len(codes))
        print("Extra products to delete:", extra_product_count)
        print("Extra variants to delete:", extra_variant_count)
        print("Legacy categories to remove:", old_categories)
        print(
            "Legacy subcategories outside retained categories:",
            old_subcategories,
        )
        print("Enquiries will not be deleted.")
        print("Product images and descriptions will be preserved.")
        print("Existing variant units will be preserved.")

        if not apply_changes:
            self.stdout.write(
                self.style.WARNING(
                    "\nDRY RUN ONLY. No database changes were made."
                )
            )
            self.stdout.write(
                "Use --apply to execute the sync."
            )
            return

        with transaction.atomic():

            # Rename Othar to Other, preserving its category ID.
            other = Category.objects.filter(name="Othar").first()

            if other:
                existing_other = Category.objects.filter(
                    name="Other"
                ).exclude(pk=other.pk).exists()

                if existing_other:
                    raise CommandError(
                        "Both Othar and Other categories exist. "
                        "Resolve this before applying the sync."
                    )

                other.name = "Other"
                other.slug = "other"
                other.save(update_fields=["name", "slug"])

            category_map = {}

            for name in sorted(expected_categories):
                slug = slugify(name)

                category, _ = Category.objects.get_or_create(
                    slug=slug,
                    defaults={"name": name},
                )

                if category.name != name:
                    category.name = name
                    category.save(update_fields=["name"])

                category_map[name] = category

            subcategory_map = {}

            for category_name, subcategory_name in sorted(
                expected_pairs
            ):
                category = category_map[category_name]

                subcategory, _ = (
                    SubCategory.objects.get_or_create(
                        category=category,
                        name=subcategory_name,
                    )
                )

                subcategory_map[
                    (category_name, subcategory_name)
                ] = subcategory

            # Build one product record per name/category/subcategory.
            product_map = {}
            final_product_ids = set()

            for key, group_records in product_groups.items():
                name, category_name, subcategory_name = key

                category = category_map[category_name]
                subcategory = subcategory_map[
                    (category_name, subcategory_name)
                ]

                # Reuse an existing matching product where possible.
                product = None

                for r in group_records:
                    candidate = variants[r["catalog_no"]].product

                    if candidate.subcategory_id == subcategory.id:
                        product = candidate
                        break

                if product is None:
                    # Clone product information from an existing variant.
                    template = variants[
                        group_records[0]["catalog_no"]
                    ].product

                    base_slug = slugify(
                        f"{name}-{subcategory_name}"
                    ) or "product"

                    slug = base_slug
                    counter = 2

                    while Product.objects.filter(slug=slug).exists():
                        slug = f"{base_slug}-{counter}"
                        counter += 1

                    product = Product.objects.create(
                        name=name,
                        slug=slug,
                        category=category,
                        subcategory=subcategory,
                        description=template.description,
                        image=template.image.name if template.image else None,
                        is_new=template.is_new,
                    )

                else:
                    product.category = category
                    product.subcategory = subcategory
                    product.save(
                        update_fields=["category", "subcategory"]
                    )

                product_map[key] = product
                final_product_ids.add(product.id)

            # Assign every variant to its correct product record.
            for r in records:
                key = (
                    r["product_name"],
                    r["category"],
                    r["subcategory"],
                )

                variant = variants[r["catalog_no"]]
                variant.product = product_map[key]
                variant.quantity = r["quantity"]
                variant.price = r["price"]

                # Preserve existing unit.
                variant.save(
                    update_fields=[
                        "product",
                        "quantity",
                        "price",
                    ]
                )

            # Remove variants not listed in Excel.
            ProductVariant.objects.exclude(
                catalog_number__in=codes
            ).delete()

            # Remove products not represented in Excel.
            Product.objects.exclude(
                id__in=final_product_ids
            ).delete()

            # Remove obsolete subcategories.
            for category_name, category in category_map.items():
                valid_names = {
                    subcategory
                    for cat, subcategory in expected_pairs
                    if cat == category_name
                }

                SubCategory.objects.filter(
                    category=category
                ).exclude(
                    name__in=valid_names
                ).delete()

            # Remove obsolete categories.
            Category.objects.exclude(
                name__in=expected_categories
            ).delete()

        self.stdout.write(
            self.style.SUCCESS(
                "\nExcel catalogue sync completed successfully."
            )
        )

        print("Final categories:", Category.objects.count())
        print("Final subcategories:", SubCategory.objects.count())
        print("Final products:", Product.objects.count())
        print("Final variants:", ProductVariant.objects.count())

