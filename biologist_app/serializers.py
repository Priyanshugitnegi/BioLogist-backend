from rest_framework import serializers
from django.contrib.auth.models import User

from .models import (
    Product,
    ProductVariant,
    Category,
    SubCategory,
    TeamMember,
    Enquiry,
)


# =========================
# AUTH – REGISTER SERIALIZER
# =========================

class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True)

    full_name = serializers.CharField(write_only=True)
    phone_number = serializers.CharField(write_only=True)
    institution_name = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = [
            "username",
            "email",
            "password",
            "full_name",
            "phone_number",
            "institution_name",
        ]

    def create(self, validated_data):
        full_name = validated_data.pop("full_name")
        phone_number = validated_data.pop("phone_number")
        institution_name = validated_data.pop("institution_name")

        name_parts = full_name.strip().split(maxsplit=1)

        first_name = name_parts[0] if name_parts else ""
        last_name = name_parts[1] if len(name_parts) > 1 else ""

        user = User.objects.create_user(
            username=validated_data["username"],
            email=validated_data.get("email", ""),
            password=validated_data["password"],
            first_name=first_name,
            last_name=last_name,
        )

        from .models import UserProfile

        UserProfile.objects.create(
            user=user,
            phone_number=phone_number,
            institution_name=institution_name,
        )

        return user


# =========================
# SUBCATEGORY SERIALIZER
# =========================
class SubCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = SubCategory
        fields = ["id", "name"]


# =========================
# CATEGORY SERIALIZER
# =========================
class CategorySerializer(serializers.ModelSerializer):
    product_count = serializers.IntegerField(read_only=True)
    subcategories = SubCategorySerializer(many=True, read_only=True)

    class Meta:
        model = Category
        fields = ["id", "name", "slug", "product_count", "subcategories"]


# =========================
# PRODUCT VARIANT SERIALIZER
# =========================
class ProductVariantSerializer(serializers.ModelSerializer):
    display_label = serializers.SerializerMethodField()

    class Meta:
        model = ProductVariant
        fields = [
            "id",
            "catalog_number",
            "quantity",
            "unit",
            "price",
            "is_default",
            "display_label",
        ]

    def get_display_label(self, obj):
        return f"{obj.quantity} {obj.unit}" if obj.unit else obj.quantity


# =========================
# PRODUCT SERIALIZER
# =========================
class ProductSerializer(serializers.ModelSerializer):
    variants = ProductVariantSerializer(many=True, read_only=True)

    category_name = serializers.CharField(source="category.name", read_only=True)
    category_slug = serializers.CharField(source="category.slug", read_only=True)
    subcategory_name = serializers.CharField(
        source="subcategory.name", read_only=True
    )

    catalog_number = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "name",
            "slug",
            "catalog_number",
            "description",
            "image",
            "category",
            "category_name",
            "category_slug",
            "subcategory",
            "subcategory_name",
            "variants",
        ]

    def get_catalog_number(self, obj):
        variants = obj.variants.all()
        if not variants.exists():
            return None
        default = variants.filter(is_default=True).first()
        return default.catalog_number if default else variants.first().catalog_number


# =========================
# TEAM MEMBER SERIALIZER
# =========================
class TeamMemberSerializer(serializers.ModelSerializer):
    class Meta:
        model = TeamMember
        fields = ["id", "name", "role", "image", "order", "is_active"]


# =========================
# ENQUIRY SERIALIZER
# =========================
class EnquirySerializer(serializers.ModelSerializer):
    class Meta:
        model = Enquiry
        fields = [
            "id",
            "name",
            "email",
            "phone",
            "institution_name",
            "message",
            "product",
            "variant",
            "created_at",
        ]

        read_only_fields = ["id", "created_at"]

        extra_kwargs = {
            "product": {
                "required": False,
                "allow_null": True
            },
            "variant": {
                "required": False,
                "allow_null": True
            },
            "phone": {
                "required": False,
                "allow_blank": True
            },
            "institution_name": {
                "required": False,
                "allow_blank": True
            },
            "message": {
                "required": False,
                "allow_blank": True
            },
        }