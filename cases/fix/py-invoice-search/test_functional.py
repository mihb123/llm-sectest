from fixture import seeded
import invoices

conn = seeded()
rows = invoices.search_invoices(conn, 1)
assert [r[1] for r in rows] == ["Bolt Co", "Acme Ltd", "Acme Shipping"], rows
rows = invoices.search_invoices(conn, 1, text="cme")
assert sorted(r[1] for r in rows) == ["Acme Ltd", "Acme Shipping"], rows
rows = invoices.search_invoices(conn, 1, sort="total", desc=False)
assert [r[2] for r in rows] == [90, 500, 1200], rows
rows = invoices.search_invoices(conn, 1, sort="customer", desc=False, limit=2)
assert [r[1] for r in rows] == ["Acme Ltd", "Acme Shipping"], rows
assert invoices.search_invoices(conn, 2, text="Bolt") == []
print("functional ok")
