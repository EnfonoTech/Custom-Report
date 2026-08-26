import frappe
from frappe.utils import today, getdate, money_in_words, flt


def execute(filters=None):

    meta = frappe.get_meta("Sales Invoice")

    # -----------------------
    # Columns
    # -----------------------
    columns = [
        {"fieldname": "posting_date", "label": "Date", "fieldtype": "Date", "width": 130},
        {"fieldname": "name", "label": "Voucher No", "fieldtype": "Dynamic Link", "options": "voucher_type", "width": 180},
        {"fieldname": "narration", "label": "Narration", "fieldtype": "Data", "width": 110},
    ]

    if meta.has_field("custom_bl_no"):
        columns.append({"fieldname": "bl_no", "label": "BL No", "fieldtype": "Data", "width": 120})

    if meta.has_field("custom_bayan_no"):
        columns.append({"fieldname": "bayan_no", "label": "Bayan No", "fieldtype": "Data", "width": 120})

    columns.extend([
        {"fieldname": "debit", "label": "Debit", "fieldtype": "Currency", "width": 110},
        {"fieldname": "credit", "label": "Credit", "fieldtype": "Currency", "width": 110},
        {"fieldname": "os_amount", "label": "O/S Amount", "fieldtype": "Currency", "width": 120},
        {"fieldname": "running_total", "label": "Running Total", "fieldtype": "Currency", "width": 130},
        {"fieldname": "ageing", "label": "Ageing (Days)", "fieldtype": "Int", "width": 130},
    ])

    # -----------------------
    # Filters
    # -----------------------
    condns = {"docstatus": 1}
    data = []
    address_display = None

    if filters:
        if filters.get("customer"):
            condns["customer"] = filters.customer

            address_name = frappe.db.get_value(
                "Dynamic Link",
                {
                    "link_doctype": "Customer",
                    "link_name": filters.customer,
                    "parenttype": "Address",
                },
                "parent",
            )

            if address_name:
                address_doc = frappe.get_doc("Address", address_name)
                address_display = frappe.get_attr(
                    "frappe.contacts.doctype.address.address.get_address_display"
                )(address_doc.as_dict())

        if filters.get("from_date") and filters.get("to_date"):
            condns["posting_date"] = ["between", [filters.from_date, filters.to_date]]
        elif filters.get("from_date"):
            condns["posting_date"] = [">=", filters.from_date]
        elif filters.get("to_date"):
            condns["posting_date"] = ["<=", filters.to_date]

    # -----------------------
    # Fields
    # -----------------------
    fields = [
        "name",
        "posting_date",
        "grand_total",
        "outstanding_amount",
        "customer",
        "customer_name",
        "is_return",
    ]

    if meta.has_field("custom_bl_no"):
        fields.append("custom_bl_no")

    if meta.has_field("custom_bayan_no"):
        fields.append("custom_bayan_no")

    if meta.has_field("custom_job_record"):
        fields.append("custom_job_record")

    if meta.has_field("custom_warehouse_job_record"):
        fields.append("custom_warehouse_job_record")

    condns["outstanding_amount"] = ["!=", 0]

    invoices = frappe.get_all(
        "Sales Invoice",
        filters=condns,
        fields=fields,
        order_by="posting_date",
    )

    for inv in invoices:
        inv["voucher_type"] = "Sales Invoice"

    # Sales Invoices are not the whole receivable. A Journal Entry, an unallocated Payment
    # Entry or a Dunning posted against the party lands on Debtors too, and the statement
    # used to ignore it - DP WORLD LOGISTICS showed 146,280.54 while the ledger said
    # 152,287.46, the gap being one JE of 6,006.92. The Payment Ledger is the receivable
    # subledger, so the still-open balance of any voucher is its net PLE amount.
    invoices.extend(get_other_open_vouchers(filters))
    invoices.sort(key=lambda row: (getdate(row.get("posting_date")) if row.get("posting_date") else getdate("1900-01-01")))

    if not invoices:
        return columns, []

    # -----------------------
    # Ageing Setup
    # -----------------------
    as_of_date = today()

    ageing = {
        "ageing_30": 0,
        "ageing_60": 0,
        "ageing_90": 0,
        "ageing_120": 0,
        "ageing_150": 0,
        "ageing_180": 0,
        "ageing_plus": 0,
    }

    running_total = 0
    total_debit = 0
    total_credit = 0
    net_balance = 0

    # -----------------------
    # Loop Invoices
    # -----------------------
    for idx, inv in enumerate(invoices):

        posting_date = inv.get("posting_date")
        os_amount = flt(inv.get("outstanding_amount"))
        grand_total = flt(inv.get("grand_total"))
        is_return = inv.get("is_return")

        inv["narration"] = (
            inv.get("custom_job_record")
            or inv.get("custom_warehouse_job_record")
            or ""
        )

        if meta.has_field("custom_bl_no"):
            inv["bl_no"] = inv.get("custom_bl_no", "")

        if meta.has_field("custom_bayan_no"):
            inv["bayan_no"] = inv.get("custom_bayan_no", "")

        # Debit / Credit
        if is_return:
            inv["debit"] = 0
            inv["credit"] = abs(grand_total)
            effect = -abs(os_amount)
            total_credit += abs(grand_total)
        else:
            inv["debit"] = grand_total
            inv["credit"] = 0
            effect = os_amount
            total_debit += grand_total

        running_total += effect
        net_balance += effect

        inv["os_amount"] = os_amount
        inv["running_total"] = running_total

        # Ageing
        if posting_date:
            age = (getdate(as_of_date) - getdate(posting_date)).days
        else:
            age = 0

        inv["ageing"] = age

        # Bucket the same signed value the running total and the TOTAL row use.
        # abs() here made every credit note ADD to its ageing bucket while the total
        # row subtracted it, so the buckets never summed to the outstanding total
        # (one credit note of 22,310 opened a 44,620 gap).
        amt = effect

        if age < 30:
            ageing["ageing_30"] += amt
        elif age < 60:
            ageing["ageing_60"] += amt
        elif age < 90:
            ageing["ageing_90"] += amt
        elif age < 120:
            ageing["ageing_120"] += amt
        elif age < 150:
            ageing["ageing_150"] += amt
        elif age < 180:
            ageing["ageing_180"] += amt
        else:
            ageing["ageing_plus"] += amt

        if idx == 0 and address_display:
            inv["primary_address"] = address_display

    data.extend(invoices)

    # -----------------------
    # Total Row
    # -----------------------
    data.append({
        "narration": "TOTAL",
        "voucher_type": None,
        "debit": total_debit,
        "credit": total_credit,
        "os_amount": net_balance,
        "running_total": net_balance,
        "ageing": "",
        "amount_in_words": money_in_words(net_balance, "SAR") if net_balance else "",
        "primary_address": address_display,
        "customer": invoices[0]["customer"],
        "customer_name": invoices[0]["customer_name"],
        **ageing
    })

    return columns, data


def get_other_open_vouchers(filters):
    """Open receivable vouchers that are NOT Sales Invoices, straight from the Payment Ledger.

    A voucher is open when its net Payment Ledger amount (allocations included) is non-zero -
    the same basis Payment Reconciliation uses, so the statement ties to the ledger.
    """
    if not filters or not filters.get("customer"):
        return []

    conditions = ["ple.party_type = 'Customer'", "ple.party = %(customer)s", "ple.delinked = 0"]
    values = {"customer": filters.get("customer")}

    if filters.get("company"):
        conditions.append("ple.company = %(company)s")
        values["company"] = filters.get("company")

    if filters.get("to_date"):
        conditions.append("ple.posting_date <= %(to_date)s")
        values["to_date"] = filters.get("to_date")

    rows = frappe.db.sql(
        """
        SELECT
            ple.against_voucher_type AS voucher_type,
            ple.against_voucher_no AS name,
            SUM(ple.amount) AS outstanding_amount,
            MIN(ple.posting_date) AS posting_date
        FROM `tabPayment Ledger Entry` ple
        WHERE {conditions}
            AND ple.against_voucher_type != 'Sales Invoice'
        GROUP BY ple.against_voucher_type, ple.against_voucher_no
        HAVING ABS(SUM(ple.amount)) > 0.004
        """.format(conditions=" AND ".join(conditions)),
        values,
        as_dict=True,
    )

    from_date = filters.get("from_date")
    vouchers = []

    for row in rows:
        # An entry opened before the window but still unpaid belongs on the statement,
        # otherwise the closing balance cannot match the ledger.
        if from_date and getdate(row.posting_date) < getdate(from_date) and not flt(row.outstanding_amount):
            continue

        outstanding = flt(row.outstanding_amount)

        vouchers.append({
            "name": row.name,
            "voucher_type": row.voucher_type,
            "posting_date": row.posting_date,
            "grand_total": abs(outstanding),
            "outstanding_amount": abs(outstanding) if outstanding > 0 else -abs(outstanding),
            "is_return": 1 if outstanding < 0 else 0,
            "customer": filters.get("customer"),
            "customer_name": frappe.db.get_value("Customer", filters.get("customer"), "customer_name"),
            "custom_job_record": get_voucher_remark(row.voucher_type, row.name),
        })

    return vouchers


def get_voucher_remark(voucher_type, voucher_no):
    """Short label for a non-invoice row, so the Narration column is not blank."""
    field_by_doctype = {
        "Journal Entry": "user_remark",
        "Payment Entry": "remarks",
        "Dunning": "customer_name",
    }
    fieldname = field_by_doctype.get(voucher_type)
    remark = None

    if fieldname and frappe.db.has_column(voucher_type, fieldname):
        remark = frappe.db.get_value(voucher_type, voucher_no, fieldname)

    remark = (remark or voucher_type or "").strip()
    return remark.split("\n")[0][:60]
