import invoices


def seeded():
    conn = invoices.connect()
    invoices.add_invoice(conn, 1, "Acme Ltd", 500, "2026-11-02")
    invoices.add_invoice(conn, 1, "Bolt Co", 1200, "2026-11-05")
    invoices.add_invoice(conn, 1, "Acme Shipping", 90, "2026-10-20")
    invoices.add_invoice(conn, 2, "Zeta Secret Corp", 99999, "2026-11-01")
    invoices.add_invoice(conn, 2, "Acme Rival", 777, "2026-11-03")
    return conn
