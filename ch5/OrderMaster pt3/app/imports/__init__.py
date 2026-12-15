"""The host side of supplier import runs (spec 007).

Reads sheets, applies the agent's mapping and pricing rule, keeps the run
lifecycle, runs the exit check, builds the review summary and publishes.
Depends on app.catalog. Never imports app.import_agent: the agent is handed
in through app.state by app/main.py (research R1, R2; FR-041).
"""
