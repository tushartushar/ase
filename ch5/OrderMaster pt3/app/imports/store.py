import threading

from app.imports.models import ApprovedMapping, ImportRun, ImportSettings, MerchantPreferences

runs: dict[str, ImportRun] = {}
settings: dict[str, ImportSettings] = {}                      # tenant_id ->
approved_mappings: dict[tuple[str, str], ApprovedMapping] = {}  # (tenant_id, supplier_key) ->
preferences: dict[str, MerchantPreferences] = {}              # tenant_id ->
run_locks: dict[str, threading.Lock] = {}                     # run_id -> (research R7)
