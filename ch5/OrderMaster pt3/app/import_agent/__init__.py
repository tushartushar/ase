"""The import agent: a hand-written loop over a model gateway (spec 007).

Depends on app.imports and app.catalog. Imported only by app/main.py, the
composition root, so host modules never depend on it (research R1; FR-041).
"""
