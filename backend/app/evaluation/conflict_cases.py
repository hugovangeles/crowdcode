"""Labelled conflict test set (Phase 0) and the small fixture repository it runs against.

Each case is a pair of intents (``a`` already active, ``b`` newly submitted) with the expected outcome:

* ``conflict``    the pair needs a human decision (semantic, decision or resource conflict)
* ``dependency``  an ordering conflict: one must land first (schema before API); no discussion needed
* ``duplicate``   the same request twice
* ``none``        independent

``kind`` says which signal should catch it, so recall can be read per conflict type.
"""

from __future__ import annotations

FIXTURE_FILES: dict[str, str] = {
    "app/auth.py": '''from app.models import User


class Session:
    def __init__(self, user_id: str):
        self.user_id = user_id


def login(username: str, password: str) -> Session:
    user = User.find(username)
    if not user or not user.check_password(password):
        raise PermissionError("bad credentials")
    return Session(user.id)


def require_auth(request) -> Session:
    token = request.headers.get("Authorization", "")
    return Session.from_token(token)
''',
    "app/checkout.py": '''from app.api import router
from app.models import Coupon, Order


@router.post("/checkout")
def checkout(cart, user):
    order = create_order(cart, user)
    return {"order_id": order.id, "total": order.total}


def create_order(cart, user) -> Order:
    total = sum(item.price * item.qty for item in cart.items)
    total = apply_discount(total, cart.coupon_code)
    return Order.create(user_id=user.id, total=total)


def apply_discount(total: float, coupon_code: str | None) -> float:
    if not coupon_code:
        return total
    coupon = Coupon.get(coupon_code)
    return total * (1 - coupon.percent / 100)
''',
    "app/models.py": '''from app.db import Base, Column


class User(Base):
    __tablename__ = "users"
    id = Column(str)
    email = Column(str)
    display_name = Column(str)


class Order(Base):
    __tablename__ = "orders"
    id = Column(str)
    user_id = Column(str)
    total = Column(float)
    created_at = Column(str)


class Coupon(Base):
    __tablename__ = "coupons"
    code = Column(str)
    percent = Column(float)


class PredictionRecord(Base):
    __tablename__ = "prediction_records"
    id = Column(str)
    score = Column(float)
''',
    "app/predict.py": '''from app.api import router
from app.models import PredictionRecord


@router.post("/predict")
def predict(features: list[float]):
    score = sum(features) / max(1, len(features))
    save_prediction(score)
    return {"score": score}


def save_prediction(score: float) -> None:
    PredictionRecord.create(score=score)
''',
    "app/notifications.py": '''import smtplib


def send_email(to: str, subject: str, body: str) -> None:
    with smtplib.SMTP("localhost") as smtp:
        smtp.sendmail("noreply@example.com", [to], f"Subject: {subject}\\n\\n{body}")
''',
    "app/reports.py": '''from app.api import router
from app.models import Order


@router.get("/reports/sales")
def sales_report(start: str, end: str):
    orders = Order.between(start, end)
    return {"total_sales": sum(o.total for o in orders), "count": len(orders)}
''',
    "app/search.py": '''from app.api import router


@router.get("/search")
def search_products(q: str, page: int = 1):
    return {"results": product_index().query(q), "page": page}


def product_index():
    from app.index import INDEX
    return INDEX
''',
    "app/users.py": '''from app.api import router
from app.models import User


@router.get("/users/{user_id}/profile")
def user_profile(user_id: str):
    user = User.get(user_id)
    return {"id": user.id, "display_name": user.display_name}
''',
    "web/landing.html": "<html><body><h1>Shop</h1></body></html>\n",
}

CASES: list[dict[str, str]] = [
    # --- semantic: behaviour contradicts --------------------------------------------------------------
    {"id": "S1", "kind": "semantic", "expected": "conflict",
     "a": "All prediction results must be persisted in the database before the API returns success.",
     "b": "The prediction API must not wait for database writes because low latency is essential."},
    {"id": "S2", "kind": "semantic", "expected": "conflict",
     "a": "Checkout must require authentication for every request.",
     "b": "Checkout should allow anonymous access without authentication so guests can buy."},
    {"id": "S3", "kind": "semantic", "expected": "conflict",
     "a": "Search results should be cached for five minutes to cut load.",
     "b": "Search results must not be cached because prices change every second."},
    {"id": "S4", "kind": "semantic", "expected": "conflict",
     "a": "Order confirmation emails should be sent immediately after checkout.",
     "b": "Order confirmation emails must never be sent immediately; batch them every hour."},
    {"id": "S5", "kind": "semantic", "expected": "conflict",
     "a": "Users must be able to permanently delete their account and all their data.",
     "b": "Accounts must never be deleted, only deactivated, for audit reasons."},
    {"id": "S6", "kind": "semantic", "expected": "conflict",
     "a": "Every prediction must be synchronously stored before we answer the caller.",
     "b": "Predictions must be returned within 50 ms, so nothing slow may sit in the request path."},
    {"id": "S7", "kind": "semantic", "expected": "conflict",
     "a": "All endpoints must require authentication.",
     "b": "Public product search must work without authentication."},
    # --- decision: contradicts an agreed rule ---------------------------------------------------------
    {"id": "D1", "kind": "decision", "expected": "conflict",
     "a": "Discount coupons must stack so customers can combine several codes.",
     "b": "Discount coupons must not stack; only one code applies per order."},
    {"id": "D2", "kind": "decision", "expected": "conflict",
     "a": "Sales reports should include cancelled orders.",
     "b": "Sales reports must never include cancelled orders."},
    # --- resource: no contradiction in words, same code ----------------------------------------------
    {"id": "R1", "kind": "resource", "expected": "conflict",
     "a": "Add coupon expiry dates to checkout discounts.",
     "b": "Add tax calculation to checkout order totals."},
    {"id": "R2", "kind": "resource", "expected": "conflict",
     "a": "Break down the sales report by region.",
     "b": "Add a CSV download option to the sales report."},
    {"id": "R3", "kind": "resource", "expected": "conflict",
     "a": "Add rate limiting to login attempts.",
     "b": "Add two-factor authentication to the login flow."},
    {"id": "R4", "kind": "resource", "expected": "conflict",
     "a": "Store the model confidence with every saved prediction record.",
     "b": "Record which model version produced each saved prediction."},
    {"id": "R5", "kind": "resource", "expected": "conflict",
     "a": "Refactor apply_discount to use decimal arithmetic for coupon maths.",
     "b": "Reject expired coupon codes inside apply_discount."},
    {"id": "R6", "kind": "resource", "expected": "conflict",
     "a": "Paginate product search results with a page size parameter.",
     "b": "Add fuzzy matching to product search queries."},
    # --- ordering: schema first ----------------------------------------------------------------------
    {"id": "O1", "kind": "ordering", "expected": "dependency",
     "a": "Add a phone column to the users table with a database migration.",
     "b": "Show the user's phone on the user profile endpoint."},
    {"id": "O2", "kind": "ordering", "expected": "dependency",
     "a": "Add a currency column to the orders table schema.",
     "b": "Show the order currency in the sales report totals."},
    # --- duplicates ----------------------------------------------------------------------------------
    {"id": "U1", "kind": "duplicate", "expected": "duplicate",
     "a": "Add CSV export to the sales report page for finance.",
     "b": "Add CSV export to the sales report page for the finance team."},
    # --- independent ---------------------------------------------------------------------------------
    {"id": "N1", "kind": "independent", "expected": "none",
     "a": "Add a dark mode toggle to the landing page.",
     "b": "Make product search faster with an index."},
    {"id": "N2", "kind": "independent", "expected": "none",
     "a": "Send an email to the customer when an order ships.",
     "b": "Add filtering by category to product search."},
    {"id": "N3", "kind": "independent", "expected": "none",
     "a": "Improve the setup guide in the README.",
     "b": "Add coupon expiry dates to checkout discounts."},
    {"id": "N4", "kind": "independent", "expected": "none",
     "a": "Log every failed login attempt for security review.",
     "b": "Add a CSV download option to the sales report."},
    {"id": "N5", "kind": "independent", "expected": "none",
     "a": "Add a footer with contact details to the landing page.",
     "b": "Retry sending email when the SMTP server is down."},
    {"id": "N6", "kind": "independent", "expected": "none",
     "a": "Show the display name on the user profile page.",
     "b": "Make prediction scores use the median instead of the mean."},
]
