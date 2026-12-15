"""Database layer: PostgreSQL engine, tenant-aware connections, and models.

Multi-tenant isolation is enforced at TWO layers:
  1. Application: TenantMiddleware resolves the tenant from the JWT into a
     ContextVar; the engine 'checkout' listener pins every connection to that
     tenant via `SET app.current_tenant`.
  2. Database: PostgreSQL Row-Level Security policies (see the Alembic RLS
     migration) restrict every row to `tenant_id = current_setting(
     'app.current_tenant')`. The app connects as a non-superuser role so the
     policies actually apply.

`tenant_id` is filled automatically by a column DEFAULT that reads the same
session variable, so existing routers need no changes to stay tenant-safe.
"""
from datetime import datetime

from sqlalchemy import (
    create_engine, event, text, FetchedValue,
    Column, Integer, BigInteger, String, Float, Numeric, Boolean, DateTime, Date, ForeignKey, Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import declarative_base, sessionmaker, relationship

from config import settings
from fastapi import Request

engine = create_engine(settings.database_url, pool_pre_ping=True, future=True,
                       pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow,
                       pool_timeout=settings.db_pool_timeout,
                       connect_args={"client_encoding": "utf8"})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)
Base = declarative_base()

# Quantities/stock: exact NUMERIC(14,3) storage, float in Python (fractional units).
_QTY = Numeric(14, 3, asdecimal=False)
_MONEY = Numeric(12, 2, asdecimal=False)     # stored exact, read as float
_UNIT = Numeric(12, 4, asdecimal=False)

# SQL expression used both as the column DEFAULT and inside RLS policies.
_TENANT_GUC = "NULLIF(current_setting('app.current_tenant', true), '')::integer"




def _tenant_col(nullable=False):
    return Column(
        Integer,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=nullable,
        index=True,
        server_default=text(_TENANT_GUC),
    )


# ===================== Tenancy =====================

class Tenant(Base):
    __tablename__ = "tenants"
    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String(50), unique=True, index=True, nullable=False)
    name = Column(String(200), nullable=False)
    cr_number = Column(String(30), nullable=True)
    vat_number = Column(String(20), nullable=True)
    national_address = Column(String(50), nullable=True)
    license_number = Column(String(50), nullable=True)   # non-profit / donation license
    entity_type = Column(String(30), nullable=False, default="nonprofit_association",
                         server_default="nonprofit_association")   # legal form (entities.py)
    name_en = Column(String(200), nullable=True)
    unified_number = Column(String(10), nullable=True)     # الرقم الموحد 7xxxxxxxxx
    freelance_doc_number = Column(String(30), nullable=True)
    business_type = Column(String(20), nullable=False, default="mixed",
                           server_default="mixed")  # donation|trade|mixed
    sales_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    donations_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    purchasing_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    vat_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    inventory_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    show_powered_by = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    verification_status = Column(String(20), nullable=False, default="verified",
                                 server_default="verified")  # verified|pending|limited|rejected
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    settings = relationship("TenantSettings", back_populates="tenant", uselist=False,
                            cascade="all, delete-orphan")


class TenantSettings(Base):
    __tablename__ = "tenant_settings"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    seller_name = Column(String(200), nullable=True)
    vat_number = Column(String(20), nullable=True)
    national_address = Column(String(300), nullable=True)
    vat_rate = Column(Float, default=15.0, nullable=False)
    city = Column(String(100), nullable=True)
    country = Column(String(100), nullable=True)
    building_number = Column(String(10), nullable=True)   # رقم المبنى (4 digits)
    street_name = Column(String(150), nullable=True)      # اسم الشارع
    district = Column(String(100), nullable=True)         # الحي
    postal_code = Column(String(10), nullable=True)       # الرمز البريدي (5 digits)
    additional_number = Column(String(10), nullable=True) # الرقم الفرعي (4 digits)
    short_address = Column(String(8), nullable=True)      # العنوان المختصر  AAAA9999
    street_name_en = Column(String(150), nullable=True)
    district_en = Column(String(100), nullable=True)
    city_en = Column(String(100), nullable=True)
    country_en = Column(String(100), nullable=True)
    address_proof_number = Column(String(30), nullable=True)
    address_proof_expiry = Column(Date, nullable=True)
    show_en_address = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    zatca_phase2 = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    zatca_phase2_since = Column(DateTime(timezone=True), nullable=True)
    receipt_thanks = Column(String(200), nullable=True)   # closing line (default by entity group)
    region = Column(String(100), nullable=True)           # المنطقة
    website = Column(String(200), nullable=True)
    logo_url = Column(String(500), nullable=True)
    favicon_url = Column(String(500), nullable=True)      # white-label
    primary_color = Column(String(9), nullable=True)      # brand primary (hex)
    accent_color = Column(String(9), nullable=True)       # brand accent (hex)
    brand_name = Column(String(120), nullable=True)       # display name override
    font_family = Column(String(80), nullable=True)       # curated web font
    ui_radius = Column(String(20), nullable=True)         # sharp | default | rounded
    receipt_footer = Column(Text, nullable=True)          # custom receipt footer line
    inventory_mode = Column(String(20), default="per_branch", nullable=False)  # shared_pool | per_branch
    fatoora_enabled_default = Column(Boolean, default=False, nullable=False)
    payment_methods = Column(String(200), default="cash,card,transfer", nullable=False)
    require_transfer_proof = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    data_retention_months = Column(Integer, nullable=True)   # PDPL retention policy (null = keep)

    tenant = relationship("Tenant", back_populates="settings")


# ===================== Existing models (now tenant-scoped) =====================

class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("tenant_id", "username", name="uq_user_tenant_username"),)

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    username = Column(String(50), index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(100), nullable=False)
    role = Column(String(20), nullable=False, default="cashier")  # admin / manager / cashier
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)  # current branch
    is_active = Column(Boolean, default=True)
    must_change_password = Column(Boolean, default=False, nullable=False)
    tokens_valid_after = Column(DateTime(timezone=True), nullable=True)   # sessions before this are ended
    permissions = Column(JSONB, nullable=True)        # list of perms.py keys; NULL for admin
    created_at = Column(DateTime, default=datetime.utcnow)

    sales = relationship("Sale", back_populates="user")
    donations = relationship("Donation", back_populates="user")


class Category(Base):
    __tablename__ = "categories"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    name = Column(String(100), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    products = relationship("Product", back_populates="category")


class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    name = Column(String(200), nullable=False)
    price = Column(Float, nullable=False)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True)
    stock = Column(_QTY, default=0)
    barcode = Column(String(64), nullable=True, index=True)
    cost_price = Column(Float, default=0, nullable=False)      # for margin/COGS
    unit = Column(String(30), nullable=True)                   # e.g. حبة، كرتون، كجم
    reorder_level = Column(_QTY, default=0, nullable=False)
    default_supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=True)
    uom_id = Column(Integer, ForeignKey("uoms.id"), nullable=True)            # base/stock unit
    purchase_uom_id = Column(Integer, ForeignKey("uoms.id"), nullable=True)   # default buying unit
    sales_uom_id = Column(Integer, ForeignKey("uoms.id"), nullable=True)      # default selling unit
    image_url = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)
    is_tax_exempt = Column(Boolean, default=False)
    is_kit = Column(Boolean, default=False, nullable=False)  # composed of other products
    is_consignment = Column(Boolean, default=False, nullable=False, server_default=text("false"))  # consigned item, hidden from owned catalog
    created_at = Column(DateTime, default=datetime.utcnow)

    category = relationship("Category", back_populates="products")
    sale_items = relationship("SaleItem", back_populates="product")


class Sale(Base):
    """A simplified tax invoice (B2C). Immutable once issued (DB trigger)."""
    __tablename__ = "sales"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    register_id = Column(Integer, ForeignKey("registers.id"), nullable=True)  # where the sale happened
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=False)  # branch (numbering)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=True)  # optional buyer
    invoice_number = Column(String(30), nullable=False)       # B01-INV-000001
    invoice_seq = Column(Integer, nullable=False)             # counter within the branch (ICV)
    invoice_type = Column(String(12), nullable=False, default="simplified")
    is_tax_invoice = Column(Boolean, nullable=False, default=True)
    uuid = Column(UUID(as_uuid=False), nullable=False)
    previous_hash = Column(String(100), nullable=True)
    invoice_hash = Column(String(100), nullable=False)
    issued_at = Column(DateTime(timezone=True), nullable=False)
    subtotal = Column(_MONEY, nullable=False)                 # total excl. VAT
    vat_amount = Column(_MONEY, nullable=False)
    exempt_amount = Column(_MONEY, nullable=False, default=0)
    total = Column(_MONEY, nullable=False)                    # incl. VAT
    seller = Column(JSONB, nullable=False)                    # seller identity at issue time
    qr_data = Column(Text, nullable=True)                     # ZATCA TLV base64 (tax invoices)
    payment_method = Column(String(20), nullable=False)       # cash|card|transfer|mixed (summary)
    card_ref = Column(String(100), nullable=True)
    change_given = Column(_MONEY, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="sales")
    items = relationship("SaleItem", back_populates="sale", cascade="all, delete-orphan")
    payments = relationship("SalePayment", back_populates="sale", order_by="SalePayment.id")
    customer = relationship("Customer")
    location = relationship("Location")


class PaymentProof(Base):
    """An uploaded bank-transfer proof. Stored privately (not under /uploads),
    served only through the API to the same tenant. Used by exactly one document."""
    __tablename__ = "payment_proofs"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    stored_name = Column(String(80), nullable=False)
    original_name = Column(String(200), nullable=True)
    mime = Column(String(60), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    used = Column(Boolean, nullable=False, default=False)
    used_ref = Column(String(40), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))


class SalePayment(Base):
    """One tender on an invoice. amount = what it paid towards the invoice
    (for cash: tendered - change). Immutable once issued (DB trigger)."""
    __tablename__ = "sale_payments"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    sale_id = Column(Integer, ForeignKey("sales.id", ondelete="CASCADE"), nullable=False, index=True)
    method = Column(String(20), nullable=False)
    amount = Column(_MONEY, nullable=False)
    tendered = Column(_MONEY, nullable=True)
    card_ref = Column(String(100), nullable=True)
    proof_id = Column(Integer, ForeignKey("payment_proofs.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    sale = relationship("Sale", back_populates="payments")


class PosDraft(Base):
    """A sale or donation waiting for its transfer proof. Not a document: no
    number, no VAT record. Its items are reserved until issued or cancelled."""
    __tablename__ = "pos_drafts"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    kind = Column(String(10), nullable=False)            # sale | donation
    status = Column(String(10), nullable=False, default="open")
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=False)
    register_id = Column(Integer, ForeignKey("registers.id"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    payload = Column(JSONB, nullable=False)
    total = Column(_MONEY, nullable=False)
    customer_label = Column(String(200), nullable=True)
    issued_ref = Column(String(30), nullable=True)
    cancel_reason = Column(String(200), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    closed_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User")


class SaleItem(Base):
    __tablename__ = "sale_items"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    quantity = Column(_QTY, nullable=False)               # in the selling unit (uom_id)
    uom_id = Column(Integer, ForeignKey("uoms.id"), nullable=True)
    price = Column(_UNIT, nullable=False)                 # per selling unit, VAT-inclusive
    is_tax_exempt = Column(Boolean, default=False)
    product_name = Column(String(200), nullable=True)     # snapshot at issue time
    uom_name = Column(String(50), nullable=True)
    vat_rate = Column(_MONEY, nullable=False, default=0)  # percent
    line_total = Column(_MONEY, nullable=False)           # incl. VAT
    line_vat = Column(_MONEY, nullable=False, default=0)
    consignment_item_id = Column(Integer, ForeignKey("consignment_items.id"), nullable=True)
    line_cost = Column(Numeric(14, 3, asdecimal=False), nullable=True)   # cost at issue (2n)

    sale = relationship("Sale", back_populates="items")
    product = relationship("Product", back_populates="sale_items")
    uom = relationship("Uom")


class Donation(Base):
    """A donation RECEIPT (not a tax invoice). Card / transfer only.
    Never deleted: an admin may void it with a reason (DB trigger enforces)."""
    __tablename__ = "donations"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=False)
    register_id = Column(Integer, ForeignKey("registers.id"), nullable=True)
    receipt_number = Column(String(30), nullable=False)      # B01-DON-000001
    receipt_seq = Column(Integer, nullable=False)
    issued_at = Column(DateTime(timezone=True), nullable=False)
    donor_name = Column(String(200), nullable=True)
    amount = Column(_MONEY, nullable=False)
    note = Column(Text, nullable=True)
    payment_method = Column(String(20), nullable=False)
    card_ref = Column(String(100), nullable=True)
    proof_id = Column(Integer, ForeignKey("payment_proofs.id"), nullable=True)
    status = Column(String(10), nullable=False, default="issued")   # issued | void
    void_reason = Column(String(300), nullable=True)
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = Column(String(100), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="donations")
    location = relationship("Location")


class KitComponent(Base):
    """One line of a kit's bill-of-materials: kit -> component x quantity.

    component_product_id may itself be a kit (nesting is allowed); cycles are
    rejected by the API. Stock is derived from leaf components, so a kit row in
    `products` keeps its own fixed price but its `stock` column is unused.
    """
    __tablename__ = "kit_components"
    __table_args__ = (
        UniqueConstraint("tenant_id", "kit_product_id", "component_product_id",
                         name="uq_kit_component"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    kit_product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"),
                            nullable=False, index=True)
    component_product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"),
                                  nullable=False, index=True)
    quantity = Column(_QTY, nullable=False, default=1)


# Tables that carry tenant_id and must have RLS enabled.
TENANT_SCOPED_TABLES = [
    "tenant_settings", "users", "categories", "products",
    "sales", "sale_items", "donations", "kit_components",
    "locations", "registers", "customers", "returns", "return_items",
    "suppliers", "supplier_documents", "uom_categories", "uoms",
    "stock_movements", "purchase_orders", "purchase_order_lines",
    "goods_receipts", "goods_receipt_lines",
]


class GoodsReceipt(Base):
    """Receiving goods against a purchase order (full or partial)."""
    __tablename__ = "goods_receipts"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    po_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=False, index=True)
    received_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    notes = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    lines = relationship("GoodsReceiptLine", back_populates="receipt",
                         cascade="all, delete-orphan")
    po = relationship("PurchaseOrder")


class GoodsReceiptLine(Base):
    __tablename__ = "goods_receipt_lines"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    receipt_id = Column(Integer, ForeignKey("goods_receipts.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    po_line_id = Column(Integer, ForeignKey("purchase_order_lines.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    qty_received = Column(_QTY, nullable=False)            # in the purchase unit
    base_qty = Column(_QTY, nullable=False)               # converted to base unit
    unit_cost = Column(Numeric(14, 3, asdecimal=False), nullable=False, default=0)

    receipt = relationship("GoodsReceipt", back_populates="lines")
    product = relationship("Product")


class PurchaseOrder(Base):
    """A purchase order to a supplier. Cannot be submitted/approved unless the
    supplier is compliant (CR/VAT/National Address verified and unexpired)."""
    __tablename__ = "purchase_orders"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False, index=True)
    po_number = Column(Integer, nullable=False)            # per-tenant sequential
    status = Column(String(20), nullable=False, default="draft")
    # draft | submitted | approved | receiving | received | closed | cancelled
    notes = Column(String(500), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    lines = relationship("PurchaseOrderLine", back_populates="po",
                         cascade="all, delete-orphan")
    supplier = relationship("Supplier")


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    po_id = Column(Integer, ForeignKey("purchase_orders.id", ondelete="CASCADE"),
                   nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    quantity = Column(_QTY, nullable=False)                # in the purchase unit
    uom_id = Column(Integer, ForeignKey("uoms.id"), nullable=True)
    unit_cost = Column(Numeric(14, 3, asdecimal=False), nullable=False, default=0)
    received_qty = Column(_QTY, nullable=False, default=0)  # in the purchase unit

    po = relationship("PurchaseOrder", back_populates="lines")
    product = relationship("Product")
    uom = relationship("Uom")


class StockMovement(Base):
    """Append-only stock ledger. `qty` is the signed change (in +, out -),
    `balance_after` is the product's base-unit stock right after the movement."""
    __tablename__ = "stock_movements"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    type = Column(String(20), nullable=False)              # in | out | adjust
    qty = Column(Numeric(14, 3, asdecimal=False), nullable=False)
    balance_after = Column(Numeric(14, 3, asdecimal=False), nullable=False)
    unit_cost = Column(Numeric(14, 3, asdecimal=False), nullable=True)
    ref_type = Column(String(30), nullable=True)           # sale | return | manual | adjustment
    ref_id = Column(Integer, nullable=True)
    note = Column(String(300), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class UomCategory(Base):
    """A unit-of-measure category (e.g. عدد/Unit, وزن/Weight, حجم/Volume).
    Conversions are only valid WITHIN a category."""
    __tablename__ = "uom_categories"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    name = Column(String(100), nullable=False)
    decimal_places = Column(Integer, nullable=False, default=3)  # display/rounding precision
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    uoms = relationship("Uom", back_populates="category", cascade="all, delete-orphan")


class Uom(Base):
    """A unit within a category. `factor` = how many REFERENCE units make up one
    of this unit (reference unit has factor 1). e.g. Weight ref=kg: g=0.001, ton=1000."""
    __tablename__ = "uoms"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    category_id = Column(Integer, ForeignKey("uom_categories.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    name = Column(String(100), nullable=False)
    factor = Column(Numeric(18, 6, asdecimal=False), nullable=False, default=1)
    is_reference = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    category = relationship("UomCategory", back_populates="uoms")


# (category_name, decimal_places, [(unit_name, factor, is_reference), ...])
DEFAULT_UOM_SEED = [
    ("عدد", 0, [("حبة", 1, True), ("دستة", 12, False), ("كرتون", 24, False)]),
    ("وزن", 3, [("كجم", 1, True), ("جرام", 0.001, False), ("طن", 1000, False)]),
    ("حجم", 3, [("لتر", 1, True), ("مل", 0.001, False)]),
]


def ensure_default_uom(db, tenant_id: int):
    """Seed default UoM categories + units for a tenant if it has none. Idempotent."""
    db.execute(text("SELECT set_config('app.current_tenant', :t, false)"),
               {"t": str(int(tenant_id))})
    if db.query(UomCategory).first() is not None:
        return
    for cat_name, dp, units in DEFAULT_UOM_SEED:
        cat = UomCategory(tenant_id=tenant_id, name=cat_name, decimal_places=dp)
        db.add(cat)
        db.flush()
        for uname, factor, is_ref in units:
            db.add(Uom(tenant_id=tenant_id, category_id=cat.id, name=uname,
                       factor=factor, is_reference=is_ref))
    db.commit()


class Supplier(Base):
    """A vendor. Cannot be issued a purchase order unless compliant (see
    supplier_documents): CR + VAT + National Address, each verified and unexpired.
    """
    __tablename__ = "suppliers"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    name = Column(String(200), nullable=False)
    iban = Column(String(34), nullable=True)
    payment_terms = Column(String(100), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Release 2j: VAT status decides input VAT on purchases and consignment dues
    vat_registered = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    registration_type = Column(String(12), nullable=False, default="cr", server_default=text("'cr'"))

    documents = relationship("SupplierDocument", back_populates="supplier",
                             cascade="all, delete-orphan")


class SupplierDocument(Base):
    """One compliance document per (supplier, doc_type): cr | vat | national_address."""
    __tablename__ = "supplier_documents"
    __table_args__ = (UniqueConstraint("supplier_id", "doc_type",
                                        name="uq_supplier_doc_type"),)
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    supplier_id = Column(Integer, ForeignKey("suppliers.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    doc_type = Column(String(30), nullable=False)     # cr | vat | national_address
    number = Column(String(100), nullable=True)
    issue_date = Column(Date, nullable=True)
    expiry_date = Column(Date, nullable=True)
    file_url = Column(String(500), nullable=True)
    is_verified = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    supplier = relationship("Supplier", back_populates="documents")


class Return(Base):
    """A return / credit note against an existing sale (full or partial)."""
    __tablename__ = "returns"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    register_id = Column(Integer, ForeignKey("registers.id"), nullable=True)
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=False)  # = original invoice's branch
    credit_note_number = Column(String(30), nullable=False)  # B01-CN-000001
    credit_note_seq = Column(Integer, nullable=False)
    original_invoice_number = Column(String(30), nullable=True)
    is_tax_invoice = Column(Boolean, nullable=False, default=True)
    uuid = Column(UUID(as_uuid=False), nullable=False)
    previous_hash = Column(String(100), nullable=True)
    invoice_hash = Column(String(100), nullable=False)
    issued_at = Column(DateTime(timezone=True), nullable=False)
    subtotal = Column(_MONEY, nullable=False)
    vat_amount = Column(_MONEY, nullable=False)
    total = Column(_MONEY, nullable=False)                   # amount refunded incl. VAT
    seller = Column(JSONB, nullable=False)
    qr_data = Column(Text, nullable=True)
    refund_method = Column(String(20), nullable=True)        # cash | card | transfer
    reason = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    items = relationship("ReturnItem", back_populates="return_ref",
                         cascade="all, delete-orphan")
    sale = relationship("Sale")


class ReturnItem(Base):
    __tablename__ = "return_items"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    return_id = Column(Integer, ForeignKey("returns.id", ondelete="CASCADE"),
                       nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    quantity = Column(_QTY, nullable=False)
    price = Column(_UNIT, nullable=False)                   # unit price at sale time
    product_name = Column(String(200), nullable=True)
    vat_rate = Column(_MONEY, nullable=False, default=0)
    line_total = Column(_MONEY, nullable=False)
    line_vat = Column(_MONEY, nullable=False, default=0)
    consignment_item_id = Column(Integer, ForeignKey("consignment_items.id"), nullable=True)
    line_cost = Column(Numeric(14, 3, asdecimal=False), nullable=True)   # cost reversed (2n)

    return_ref = relationship("Return", back_populates="items")
    product = relationship("Product")


class Customer(Base):
    """A buyer, captured at the POS. Optional on a sale (walk-ins have none).

    vat_number + address support ZATCA standard (B2B) invoices later; simplified
    (B2C) receipts need only a name/phone.
    """
    __tablename__ = "customers"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    name = Column(String(200), nullable=False)
    phone = Column(String(30), nullable=True, index=True)
    email = Column(String(200), nullable=True)
    vat_number = Column(String(20), nullable=True)
    address = Column(String(300), nullable=True)
    city = Column(String(100), nullable=True)
    erased_at = Column(DateTime, nullable=True)   # PDPL erasure marker
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class Location(Base):
    """A branch/site of a tenant."""
    __tablename__ = "locations"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    name = Column(String(150), nullable=False)
    code = Column(String(10), nullable=True, server_default=FetchedValue())   # B01… — assigned by DB trigger, unique per tenant
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    registers = relationship("Register", back_populates="location",
                             cascade="all, delete-orphan")


class Register(Base):
    """A point-of-sale register/till that belongs to a location."""
    __tablename__ = "registers"
    id = Column(Integer, primary_key=True, index=True)
    tenant_id = _tenant_col()
    location_id = Column(Integer, ForeignKey("locations.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    name = Column(String(150), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    location = relationship("Location", back_populates="registers")


def ensure_default_branch(db, tenant_id: int):
    """Create a default branch + register for a tenant if it has none.

    Idempotent. Assumes the caller may not have pinned the tenant, so it pins
    it here (RLS) before inserting.
    """
    db.execute(text("SELECT set_config('app.current_tenant', :t, false)"),
               {"t": str(int(tenant_id))})
    loc = db.query(Location).first()
    if loc is None:
        loc = Location(tenant_id=tenant_id, name="الفرع الرئيسي")
        db.add(loc)
        db.flush()
    if db.query(Register).filter(Register.location_id == loc.id).first() is None:
        db.add(Register(tenant_id=tenant_id, location_id=loc.id, name="الصندوق 1"))
    db.commit()


class RegisterClosing(Base):
    """Wave 2: end-of-day / register (Z) closing — a cash-up snapshot per register."""
    __tablename__ = "register_closings"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    register_id = Column(Integer, ForeignKey("registers.id", ondelete="CASCADE"), nullable=False, index=True)
    opened_at = Column(DateTime, nullable=True)     # since previous close (null = first)
    closed_at = Column(DateTime, nullable=False, server_default=text("now()"))
    closed_by = Column(String(100), nullable=True)
    opening_float = Column(Float, nullable=False, default=0, server_default=text("0"))
    sales_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    total_sales = Column(Float, nullable=False, default=0, server_default=text("0"))
    cash_sales = Column(Float, nullable=False, default=0, server_default=text("0"))
    card_sales = Column(Float, nullable=False, default=0, server_default=text("0"))
    transfer_sales = Column(Float, nullable=False, default=0, server_default=text("0"))
    other_sales = Column(Float, nullable=False, default=0, server_default=text("0"))
    cash_refunds = Column(Float, nullable=False, default=0, server_default=text("0"))
    expected_cash = Column(Float, nullable=False, default=0, server_default=text("0"))
    counted_cash = Column(Float, nullable=False, default=0, server_default=text("0"))
    variance = Column(Float, nullable=False, default=0, server_default=text("0"))
    note = Column(Text, nullable=True)


# ===================== Wave 1: security & integrity =====================

class LoginAttempt(Base):
    """Brute-force protection (pre-auth; not tenant-scoped)."""
    __tablename__ = "login_attempts"
    id = Column(Integer, primary_key=True)
    tenant_slug = Column(String(63), nullable=False)
    username = Column(String(100), nullable=False)
    failed_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    locked_until = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, server_default=text("now()"))
    __table_args__ = (UniqueConstraint("tenant_slug", "username", name="uq_login_attempt"),)


class IdempotencyKey(Base):
    """De-duplicate POSTs (sales/donations) so retries never double-post."""
    __tablename__ = "idempotency_keys"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    idem_key = Column(String(120), nullable=False)
    endpoint = Column(String(60), nullable=False)
    response_json = Column(Text, nullable=False)
    created_at = Column(DateTime, server_default=text("now()"))
    __table_args__ = (UniqueConstraint("tenant_id", "idem_key", "endpoint", name="uq_idem"),)


class TenantAuditLog(Base):
    """Tenant-side audit trail for sensitive actions (e.g. refunds)."""
    __tablename__ = "tenant_audit_log"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    user_id = Column(Integer, nullable=True)
    username = Column(String(100), nullable=True)
    action = Column(String(60), nullable=False)
    target = Column(String(120), nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=text("now()"))


# ===================== Release 2b: platform console =====================

class PlatformAdmin(Base):
    """A platform operator (admin.sahlpos…). Not a tenant user; 2FA mandatory."""
    __tablename__ = "platform_admins"
    id = Column(Integer, primary_key=True)
    username = Column(String(50), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(100), nullable=False)
    email = Column(String(200), nullable=True)
    totp_secret = Column(Text, nullable=True)            # Fernet-encrypted
    totp_enabled = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    totp_last_step = Column(BigInteger, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    failed_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    locked_until = Column(DateTime(timezone=True), nullable=True)
    last_login_at = Column(DateTime(timezone=True), nullable=True)
    last_login_ip = Column(String(64), nullable=True)
    password_changed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))


class PlatformAuditLog(Base):
    """Append-only trail of platform actions (DB trigger forbids UPDATE/DELETE)."""
    __tablename__ = "platform_audit_log"
    id = Column(BigInteger, primary_key=True)
    admin_id = Column(Integer, nullable=True)
    username = Column(String(50), nullable=True)
    action = Column(String(60), nullable=False)
    tenant_ref = Column(Integer, nullable=True)          # no FK: survives tenant deletion
    tenant_slug = Column(String(50), nullable=True)
    target = Column(String(200), nullable=True)
    detail = Column(JSONB, nullable=True)
    ip = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))


# ===================== Consignment (v1) =====================

class Consignor(Base):
    __tablename__ = "consignors"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    name = Column(String(200), nullable=False)
    phone = Column(String(30), nullable=True)
    email = Column(String(200), nullable=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)  # optional link
    default_commission_percent = Column(Float, nullable=False, default=0, server_default=text("0"))
    default_pricing_model = Column(String(8), nullable=False, default="percent", server_default=text("'percent'"))
    odoo_name = Column(String(200), nullable=True)      # the supplier's name in Odoo (import matching)
    return_period_days = Column(Integer, nullable=True)   # expiry/return window
    payout_terms = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at = Column(DateTime, server_default=text("now()"))


class ConsignmentIntake(Base):
    __tablename__ = "consignment_intakes"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    consignor_id = Column(Integer, ForeignKey("consignors.id", ondelete="CASCADE"), nullable=False, index=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=text("now()"))


class ConsignmentItem(Base):
    __tablename__ = "consignment_items"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    intake_id = Column(Integer, ForeignKey("consignment_intakes.id", ondelete="CASCADE"), nullable=False, index=True)
    consignor_id = Column(Integer, ForeignKey("consignors.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    qty_received = Column(_QTY, nullable=False)
    qty_remaining = Column(_QTY, nullable=False)
    unit_price = Column(Float, nullable=False)          # agreed sale price
    commission_percent = Column(Float, nullable=False, default=0, server_default=text("0"))  # shop's %
    pricing_model = Column(String(8), nullable=False, default="percent", server_default=text("'percent'"))
    supplier_price = Column(Numeric(12, 2, asdecimal=False), nullable=True)   # fixed model, before VAT
    barcode = Column(String(40), nullable=True, index=True)
    status = Column(String(12), nullable=False, default="active", server_default=text("'active'"))
    returned_qty = Column(_QTY, nullable=False, default=0, server_default=text("0"))
    created_at = Column(DateTime, server_default=text("now()"))


class ConsignmentLedger(Base):
    __tablename__ = "consignment_ledger"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    consignor_id = Column(Integer, ForeignKey("consignors.id", ondelete="CASCADE"), nullable=False, index=True)
    entry_type = Column(String(12), nullable=False)     # accrual | payout
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=True)
    consignment_item_id = Column(Integer, ForeignKey("consignment_items.id"), nullable=True)
    amount = Column(Float, nullable=False)              # +accrual (owed to consignor), -payout
    note = Column(Text, nullable=True)
    # Release 2j: the figures behind the amount
    qty = Column(Numeric(14, 3, asdecimal=False), nullable=True)
    retail_gross = Column(Numeric(12, 2, asdecimal=False), nullable=True)
    retail_net = Column(Numeric(12, 2, asdecimal=False), nullable=True)
    supplier_net = Column(Numeric(12, 2, asdecimal=False), nullable=True)
    supplier_vat = Column(Numeric(12, 2, asdecimal=False), nullable=True)
    vat_registered = Column(Boolean, nullable=True)
    accrual_id = Column(Integer, ForeignKey("consignment_ledger.id"), nullable=True)
    return_id = Column(Integer, ForeignKey("returns.id"), nullable=True)
    doc_type = Column(String(20), nullable=True)
    doc_number = Column(String(60), nullable=True)
    doc_date = Column(Date, nullable=True)
    created_at = Column(DateTime, server_default=text("now()"))


class ConsignmentPriceChange(Base):
    """A change of a consigned lot's selling price (release 2o). Insert-only log."""
    __tablename__ = "consignment_price_changes"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    consignment_item_id = Column(Integer, ForeignKey("consignment_items.id", ondelete="CASCADE"), nullable=False)
    consignor_id = Column(Integer, ForeignKey("consignors.id", ondelete="CASCADE"), nullable=False)
    qty_remaining = Column(Numeric(14, 3, asdecimal=False), nullable=True)
    old_unit_price = Column(Numeric(12, 2, asdecimal=False), nullable=False)
    new_unit_price = Column(Numeric(12, 2, asdecimal=False), nullable=False)
    old_supplier_price = Column(Numeric(12, 2, asdecimal=False), nullable=True)
    new_supplier_price = Column(Numeric(12, 2, asdecimal=False), nullable=True)
    source = Column(String(10), nullable=False, default="manual")      # manual | odoo
    note = Column(Text, nullable=True)
    changed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))


class ReportSchedule(Base):
    """A report e-mailed on a schedule (release 2n)."""
    __tablename__ = "report_schedules"
    id = Column(Integer, primary_key=True)
    tenant_id = _tenant_col()
    name = Column(String(120), nullable=False)
    report_key = Column(String(40), nullable=False)
    params = Column(JSONB, nullable=False, default=dict)
    period = Column(String(20), nullable=False, default="yesterday")
    frequency = Column(String(10), nullable=False)             # daily | weekly | monthly
    weekday = Column(Integer, nullable=True)                   # 0 = Monday … 6 = Sunday
    month_day = Column(Integer, nullable=True)                 # 1..28
    send_hour = Column(Integer, nullable=False, default=7)     # Riyadh hour
    formats = Column(String(10), nullable=False, default="pdf")  # pdf | xlsx | both
    recipients = Column(JSONB, nullable=False, default=list)
    is_active = Column(Boolean, nullable=False, default=True)
    next_run_at = Column(DateTime(timezone=True), nullable=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    last_status = Column(String(10), nullable=True)            # sent | failed | skipped
    last_error = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))


def get_db(request: Request):
    """Yield a session bound to ONE dedicated connection, pinned to the caller's
    tenant for the whole request.

    Pinning a single connection (rather than 'a session') is essential: after a
    commit, SQLAlchemy may otherwise use a different pooled connection for a
    refresh/lazy-load — one where app.current_tenant isn't set — and RLS would
    hide the just-written row (InvalidRequestError: Could not refresh instance).
    """
    from tenancy import extract_token, decode_token
    tid = None
    sub = None
    token = extract_token(request)
    if token:
        payload = decode_token(token)
        if payload:
            tid = payload.get("tid")
            sub = payload.get("sub")
            request.state.token_iat_ms = int(payload.get("iat_ms") or 0)

    connection = engine.connect()
    connection.execute(text("SELECT set_config('app.current_tenant', :t, false)"),
                       {"t": "" if tid is None else str(int(tid))})
    connection.commit()

    db = SessionLocal(bind=connection)
    request.state.tenant_id = int(tid) if tid is not None else None
    request.state.username = sub
    try:
        yield db
    finally:
        db.close()
        try:
            connection.execute(text("SELECT set_config('app.current_tenant', '', false)"))
            connection.commit()
        except Exception:
            pass
        connection.close()


def create_tables():
    Base.metadata.create_all(bind=engine)
