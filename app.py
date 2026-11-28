"""
Library Management System
Python 3 + Streamlit + SQLite
Run with:  streamlit run app.py
"""
import sqlite3
from datetime import date, timedelta

import pandas as pd
import streamlit as st

DB_FILE = "library.db"
BORROW_LIMIT = {"Student": 3, "Teacher": 5}   # max books per member type
LOAN_DAYS = {"Student": 14, "Teacher": 30}    # loan period in days
FINE_PER_DAY = 10                             # Rs. per late day


# ----------------------------- DATABASE LAYER -----------------------------
def get_conn():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with get_conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS books (
            book_id          INTEGER PRIMARY KEY AUTOINCREMENT,
            title            TEXT NOT NULL,
            author           TEXT NOT NULL,
            total_copies     INTEGER NOT NULL CHECK (total_copies >= 1),
            available_copies INTEGER NOT NULL CHECK (available_copies >= 0)
        );
        CREATE TABLE IF NOT EXISTS members (
            member_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            member_type TEXT NOT NULL CHECK (member_type IN ('Student','Teacher')),
            email       TEXT,
            joined_on   TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS transactions (
            txn_id      INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id     INTEGER NOT NULL REFERENCES books(book_id),
            member_id   INTEGER NOT NULL REFERENCES members(member_id),
            issue_date  TEXT NOT NULL,
            due_date    TEXT NOT NULL,
            return_date TEXT,
            fine        INTEGER NOT NULL DEFAULT 0
        );
        """)


# ------------------------------ BOOK FUNCTIONS ----------------------------
def add_book(title, author, copies):
    title, author = title.strip(), author.strip()
    if not title or not author:
        return False, "Title and author are required."
    if copies < 1:
        return False, "Copies must be at least 1."
    with get_conn() as c:
        c.execute("INSERT INTO books (title, author, total_copies, available_copies) "
                  "VALUES (?,?,?,?)", (title, author, copies, copies))
    return True, f"Book '{title}' added."


def delete_book(book_id):
    with get_conn() as c:
        if not c.execute("SELECT 1 FROM books WHERE book_id=?", (book_id,)).fetchone():
            return False, "Book not found."
        out = c.execute("SELECT COUNT(*) FROM transactions WHERE book_id=? "
                        "AND return_date IS NULL", (book_id,)).fetchone()[0]
        if out:
            return False, "Cannot delete: copies of this book are currently issued."
        c.execute("DELETE FROM transactions WHERE book_id=?", (book_id,))
        c.execute("DELETE FROM books WHERE book_id=?", (book_id,))
    return True, "Book deleted."


def search_books(query=""):
    q = f"%{query.strip()}%"
    with get_conn() as c:
        rows = c.execute("SELECT book_id AS ID, title AS Title, author AS Author, "
                         "total_copies AS Total, available_copies AS Available "
                         "FROM books WHERE title LIKE ? OR author LIKE ? "
                         "ORDER BY title", (q, q)).fetchall()
    return pd.DataFrame([dict(r) for r in rows])


# ---------------------------- MEMBER FUNCTIONS ----------------------------
def add_member(name, member_type, email):
    if not name.strip():
        return False, "Name is required."
    if member_type not in BORROW_LIMIT:
        return False, "Member type must be Student or Teacher."
    with get_conn() as c:
        cur = c.execute("INSERT INTO members (name, member_type, email, joined_on) "
                        "VALUES (?,?,?,?)",
                        (name.strip(), member_type, email.strip(), date.today().isoformat()))
    return True, f"Member registered with ID {cur.lastrowid}."


def list_members():
    with get_conn() as c:
        rows = c.execute("SELECT m.member_id AS ID, m.name AS Name, "
                         "m.member_type AS Type, m.email AS Email, "
                         "(SELECT COUNT(*) FROM transactions t WHERE t.member_id=m.member_id "
                         " AND t.return_date IS NULL) AS 'Books Held' "
                         "FROM members m ORDER BY m.member_id").fetchall()
    return pd.DataFrame([dict(r) for r in rows])


# ------------------------- ISSUE / RETURN / FINES -------------------------
def calc_fine(due_date, returned_on):
    """Fine = days late * FINE_PER_DAY (0 if on time)."""
    late = (returned_on - due_date).days
    return max(0, late) * FINE_PER_DAY


def issue_book(book_id, member_id, issue_date=None):
    issue_date = issue_date or date.today()
    with get_conn() as c:
        book = c.execute("SELECT * FROM books WHERE book_id=?", (book_id,)).fetchone()
        member = c.execute("SELECT * FROM members WHERE member_id=?", (member_id,)).fetchone()
        if not book:
            return False, "Book ID not found."
        if not member:
            return False, "Member ID not found."
        if book["available_copies"] < 1:
            return False, "No copies of this book are available."
        held = c.execute("SELECT COUNT(*) FROM transactions WHERE member_id=? "
                         "AND return_date IS NULL", (member_id,)).fetchone()[0]
        limit = BORROW_LIMIT[member["member_type"]]
        if held >= limit:
            return False, (f"Borrow limit reached: {member['member_type']}s can hold "
                           f"{limit} books.")
        dup = c.execute("SELECT 1 FROM transactions WHERE member_id=? AND book_id=? "
                        "AND return_date IS NULL", (member_id, book_id)).fetchone()
        if dup:
            return False, "This member already has a copy of this book."
        due = issue_date + timedelta(days=LOAN_DAYS[member["member_type"]])
        c.execute("INSERT INTO transactions (book_id, member_id, issue_date, due_date) "
                  "VALUES (?,?,?,?)",
                  (book_id, member_id, issue_date.isoformat(), due.isoformat()))
        c.execute("UPDATE books SET available_copies = available_copies - 1 "
                  "WHERE book_id=?", (book_id,))
    return True, f"Issued '{book['title']}' to {member['name']}. Due on {due}."


def return_book(book_id, member_id, return_date=None):
    return_date = return_date or date.today()
    with get_conn() as c:
        t = c.execute("SELECT * FROM transactions WHERE book_id=? AND member_id=? "
                      "AND return_date IS NULL", (book_id, member_id)).fetchone()
        if not t:
            return False, "No active issue found for this book and member.", 0
        fine = calc_fine(date.fromisoformat(t["due_date"]), return_date)
        c.execute("UPDATE transactions SET return_date=?, fine=? WHERE txn_id=?",
                  (return_date.isoformat(), fine, t["txn_id"]))
        c.execute("UPDATE books SET available_copies = available_copies + 1 "
                  "WHERE book_id=?", (book_id,))
    msg = "Book returned on time." if fine == 0 else f"Book returned late. Fine: Rs. {fine}."
    return True, msg, fine


def overdue_books(today=None):
    today = today or date.today()
    with get_conn() as c:
        rows = c.execute("SELECT t.txn_id, b.book_id, b.title, m.member_id, m.name, "
                         "m.member_type, t.issue_date, t.due_date "
                         "FROM transactions t JOIN books b ON b.book_id=t.book_id "
                         "JOIN members m ON m.member_id=t.member_id "
                         "WHERE t.return_date IS NULL AND t.due_date < ? "
                         "ORDER BY t.due_date", (today.isoformat(),)).fetchall()
    data = []
    for r in rows:
        days = (today - date.fromisoformat(r["due_date"])).days
        data.append({"Book ID": r["book_id"], "Title": r["title"],
                     "Member ID": r["member_id"], "Member": r["name"],
                     "Type": r["member_type"], "Issued": r["issue_date"],
                     "Due": r["due_date"], "Days Overdue": days,
                     "Fine (Rs.)": days * FINE_PER_DAY})
    return pd.DataFrame(data)


def issued_books():
    with get_conn() as c:
        rows = c.execute("SELECT b.book_id AS 'Book ID', b.title AS Title, "
                         "m.member_id AS 'Member ID', m.name AS Member, "
                         "t.issue_date AS Issued, t.due_date AS Due "
                         "FROM transactions t JOIN books b ON b.book_id=t.book_id "
                         "JOIN members m ON m.member_id=t.member_id "
                         "WHERE t.return_date IS NULL ORDER BY t.due_date").fetchall()
    return pd.DataFrame([dict(r) for r in rows])


def history():
    with get_conn() as c:
        rows = c.execute("SELECT t.txn_id AS 'Txn', b.title AS Title, m.name AS Member, "
                         "t.issue_date AS Issued, t.due_date AS Due, "
                         "t.return_date AS Returned, t.fine AS 'Fine (Rs.)' "
                         "FROM transactions t JOIN books b ON b.book_id=t.book_id "
                         "JOIN members m ON m.member_id=t.member_id "
                         "ORDER BY t.txn_id DESC").fetchall()
    return pd.DataFrame([dict(r) for r in rows])


def stats():
    with get_conn() as c:
        return {
            "Titles": c.execute("SELECT COUNT(*) FROM books").fetchone()[0],
            "Members": c.execute("SELECT COUNT(*) FROM members").fetchone()[0],
            "Issued": c.execute("SELECT COUNT(*) FROM transactions "
                                "WHERE return_date IS NULL").fetchone()[0],
            "Overdue": len(overdue_books()),
            "Fines Collected": c.execute("SELECT COALESCE(SUM(fine),0) FROM transactions"
                                         ).fetchone()[0],
        }


# --------------------------------- UI -------------------------------------
def show(df, empty_msg="No records found."):
    if df.empty:
        st.info(empty_msg)
    else:
        st.dataframe(df, use_container_width=True, hide_index=True)


def notify(ok, msg):
    (st.success if ok else st.error)(msg)


def main():
    st.set_page_config(page_title="Library Management System", page_icon="📚",
                       layout="wide")
    init_db()
    st.title("📚 Library Management System")
    page = st.sidebar.radio("Menu", ["Dashboard", "Books", "Members",
                                     "Issue Book", "Return Book",
                                     "Overdue Books", "History"])
    st.sidebar.caption(f"Student: {BORROW_LIMIT['Student']} books / {LOAN_DAYS['Student']} days\n\n"
                       f"Teacher: {BORROW_LIMIT['Teacher']} books / {LOAN_DAYS['Teacher']} days\n\n"
                       f"Fine: Rs. {FINE_PER_DAY} per late day")

    if page == "Dashboard":
        s = stats()
        cols = st.columns(len(s))
        for col, (k, v) in zip(cols, s.items()):
            col.metric(k, v)
        st.subheader("Copies available per book")
        df = search_books("")
        if not df.empty:
            st.bar_chart(df.set_index("Title")[["Available", "Total"]])

    elif page == "Books":
        t1, t2, t3 = st.tabs(["Search", "Add Book", "Delete Book"])
        with t1:
            q = st.text_input("Search by title or author")
            show(search_books(q), "No matching books.")
        with t2:
            with st.form("add_book", clear_on_submit=True):
                title = st.text_input("Title")
                author = st.text_input("Author")
                copies = st.number_input("Copies", min_value=1, value=1, step=1)
                if st.form_submit_button("Add Book"):
                    notify(*add_book(title, author, int(copies)))
        with t3:
            show(search_books(""), "No books in the library.")
            bid = st.number_input("Book ID to delete", min_value=1, step=1)
            if st.button("Delete Book"):
                notify(*delete_book(int(bid)))

    elif page == "Members":
        t1, t2 = st.tabs(["All Members", "Register Member"])
        with t1:
            show(list_members(), "No members registered.")
        with t2:
            with st.form("add_member", clear_on_submit=True):
                name = st.text_input("Full name")
                mtype = st.selectbox("Member type", ["Student", "Teacher"])
                email = st.text_input("Email (optional)")
                if st.form_submit_button("Register"):
                    notify(*add_member(name, mtype, email))

    elif page == "Issue Book":
        st.subheader("Issue a book")
        show(search_books(""), "Add books first.")
        show(list_members(), "Register members first.")
        c1, c2 = st.columns(2)
        bid = c1.number_input("Book ID", min_value=1, step=1, key="ib")
        mid = c2.number_input("Member ID", min_value=1, step=1, key="im")
        if st.button("Issue Book"):
            notify(*issue_book(int(bid), int(mid)))

    elif page == "Return Book":
        st.subheader("Return a book")
        show(issued_books(), "No books are currently issued.")
        c1, c2 = st.columns(2)
        bid = c1.number_input("Book ID", min_value=1, step=1, key="rb")
        mid = c2.number_input("Member ID", min_value=1, step=1, key="rm")
        if st.button("Return Book"):
            ok, msg, fine = return_book(int(bid), int(mid))
            notify(ok, msg)

    elif page == "Overdue Books":
        st.subheader("Overdue books")
        show(overdue_books(), "No overdue books. 🎉")

    elif page == "History":
        st.subheader("All transactions")
        show(history(), "No transactions yet.")


if __name__ == "__main__":
    main()
