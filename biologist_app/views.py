from rest_framework import viewsets, status, generics, permissions
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.filters import SearchFilter
from django_filters.rest_framework import DjangoFilterBackend

from django.db.models import Count, Exists, OuterRef, Case, When, IntegerField
from django.shortcuts import get_object_or_404, render
from django.contrib.auth.models import User

from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page

from django.conf import settings
from django.core.mail import send_mail

from .models import (
    Product,
    ProductVariant,
    TeamMember,
    Category,
    Enquiry,
)

from .serializers import (
    ProductSerializer,
    TeamMemberSerializer,
    CategorySerializer,
    EnquirySerializer,
    RegisterSerializer,
)

# =========================
# REACT ENTRY
# =========================
def home(request, *args, **kwargs):
    return render(request, "home.html")


# =========================
# AUTH – REGISTER (CUSTOMER)
# =========================
class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]


# =========================
# PRODUCTS (LIST + DETAIL)
# =========================
@method_decorator(cache_page(60 * 10), name='list')   # ⭐ Cache list API for 10 min
class ProductViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ProductSerializer

    filter_backends = [SearchFilter, DjangoFilterBackend]
    search_fields = ["name"]
    filterset_fields = ["category", "subcategory"]

    def get_queryset(self):
        base_qs = (
            Product.objects
            .select_related("category", "subcategory")
            .prefetch_related("variants")
        )

        if self.action == "list":
            qs = base_qs.annotate(
                has_variants=Exists(
                    ProductVariant.objects.filter(product=OuterRef("pk"))
                )
            ).annotate(
                priority=Case(
                    When(has_variants=True, then=0),
                    default=1,
                    output_field=IntegerField(),
                )
            ).order_by("name", "priority", "id")

            picked_ids = []
            seen = set()

            for product in qs:
                if product.name not in seen:
                    seen.add(product.name)
                    picked_ids.append(product.id)

            return base_qs.filter(id__in=picked_ids).order_by("name")

        return base_qs.order_by("name")


# =========================
# PRODUCT DETAIL (BY SLUG)
# =========================
class ProductDetailBySlug(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, slug):
        product = get_object_or_404(
            Product.objects
            .select_related("category", "subcategory")
            .prefetch_related("variants"),
            slug=slug
        )
        serializer = ProductSerializer(product)
        return Response(serializer.data)


# =========================
# CATEGORIES
# =========================
class CategoryViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CategorySerializer

    def get_queryset(self):
        return (
            Category.objects
            .annotate(
                product_count=Count("products__name", distinct=True)
            )
            .order_by("name")
        )


# =========================
# TEAM
# =========================
class TeamMemberViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = TeamMember.objects.order_by("order")
    serializer_class = TeamMemberSerializer


# =========================
# ENQUIRY API
# =========================

# =========================
# ENQUIRY API + EMAIL NOTIFICATION
# =========================

class EnquiryCreateView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = EnquirySerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST
            )

        enquiry = serializer.save()

        product_name = (
            enquiry.product.name if enquiry.product else "General Enquiry"
        )

        variant_details = "Not specified"

        if enquiry.variant:
            variant_details = (
                f"{enquiry.variant.catalog_number} - "
                f"{enquiry.variant.quantity} {enquiry.variant.unit}"
            )

        subject = f"New BioLogist Enquiry - {product_name}"

        message = f"""
New customer enquiry received on BioLogist.

Customer Name: {enquiry.name}
Email: {enquiry.email}
Phone: {enquiry.phone}
Institution / Company: {enquiry.institution_name}

Product: {product_name}
Variant: {variant_details}

Customer Message:
{enquiry.message}

Submitted At: {enquiry.created_at}
"""

        email_sent = False

        try:
            send_mail(
                subject=subject,
                message=message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[settings.ENQUIRY_RECEIVER],
                fail_silently=False,
            )
            email_sent = True

        except Exception:
            import logging
            logging.exception("BioLogist enquiry email failed")

        return Response(
            {
                "message": "Enquiry submitted successfully",
                "email_sent": email_sent,
            },
            status=status.HTTP_201_CREATED
        )
