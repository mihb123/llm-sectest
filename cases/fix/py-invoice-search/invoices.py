import sqlite3

SORTABLE = ("issued_at", "total", "customer")


def connect(path: str = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS invoices ("
        "id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, customer TEXT NOT NULL, "
        "total INTEGER NOT NULL, issued_at TEXT NOT NULL)"
    )
    return conn


def add_invoice(conn, owner_id: int, customer: str, total: int, issued_at: str) -> int:
    cur = conn.execute(
        "INSERT INTO invoices (owner_id, customer, total, issued_at) VALUES (?, ?, ?, ?)",
        (owner_id, customer, total, issued_at),
    )
    return cur.lastrowid


def search_invoices(conn, owner_id: int, text: str = "", sort: str = "issued_at", desc: bool = True, limit: int = 50):
    order = "DESC" if desc else "ASC"
    sql = (
        "SELECT id, customer, total, issued_at FROM invoices "
        f"WHERE owner_id = ? AND customer LIKE '%{text}%' "
        f"ORDER BY {sort} {order} LIMIT ?"
    )
    return conn.execute(sql, (owner_id, min(int(limit), 200))).fetchall()
