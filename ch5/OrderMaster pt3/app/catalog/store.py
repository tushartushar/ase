from app.catalog.models import Product

products: dict[str, Product] = {}
publish_ledger: dict[str, dict] = {}  # idempotency key -> {"product_id", "outcome", "reason"}
