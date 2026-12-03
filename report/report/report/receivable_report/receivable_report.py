import frappe
from frappe.utils import today, getdate, money_in_words, flt

def get_gl_balance(customer, company):
    ar_account = frappe.db.get_value(
        'Company', company, 'default_receivable_account'
    )

    result = frappe.db.sql("""
        SELECT SUM(debit) - SUM(credit) AS balance
        FROM `tabGL Entry`
        WHERE party_type = 'Customer'
          AND party = %(customer)s
          AND account = %(account)s         
          AND is_cancelled = 0
    """, {
        'customer': customer,
        'account': ar_account       
    }, as_dict=True)

    return flt(result[0].balance, 2) if result else 0.00


def execute(filters=None):
    columns = [
        {"fieldname": "posting_date", "label": "Date", "fieldtype": "Date", "width": 120},
        {"fieldname": "name", "label": "Voucher No", "fieldtype": "Link", "options": "Sales Invoice", "width": 200},
        {"fieldname": "po_no", "label": "Customer PO No", "fieldtype": "Data", "width": 150},
        {"fieldname": "bl_awb_no", "label": "BL/AWB No", "fieldtype": "Data", "width": 130},
        {"fieldname": "po_bl_no", "label": "PO/BL No", "fieldtype": "Data", "width": 130},
        {"fieldname": "amount", "label": "Invoice Amount", "fieldtype": "Currency", "width": 150},
        {"fieldname": "os_amount", "label": "O/S Amount", "fieldtype": "Currency", "width": 150},
        {"fieldname": "running_total", "label": "Running Total", "fieldtype": "Currency", "width": 150},  
        {"fieldname": "ageing", "label": "Ageing", "fieldtype": "Int", "width": 120}
    ]

    condns = {'docstatus': 1}
    data = []
    address_display = None

    if filters:
        if filters.customer:
            condns['customer'] = filters.customer
            address_name = frappe.db.get_value("Dynamic Link", {
                "link_doctype": "Customer",
                "link_name": filters.customer,
                "parenttype": "Address"
            }, "parent")
            if address_name:
                address_doc = frappe.get_doc("Address", address_name)
                address_display = frappe.get_attr(
                    'frappe.contacts.doctype.address.address.get_address_display'
                )(address_doc.as_dict())

        if filters.get('from_date') and filters.get('to_date'):
            condns["posting_date"] = ["between", [filters.from_date, filters.to_date]]
        elif filters.get('from_date'):
            condns["posting_date"] = [">=", filters.from_date]
        elif filters.get('to_date'):
            condns["posting_date"] = ["<=", filters.to_date]

    fields = [
        'name', 'posting_date', 'grand_total', 'outstanding_amount',
        'cost_center', 'customer', 'customer_name','po_no','company'
    ]
    meta = frappe.get_meta('Sales Invoice')

    if meta.has_field('custom_awb__mbl'):
        fields.append('custom_awb__mbl')

    if meta.has_field('custom_remarks_custom'):
        fields.append('custom_remarks_custom')

    if meta.has_field('custom_job_record'):
        fields.append('custom_job_record')

    if meta.has_field('custom_warehouse_job_record'):
        fields.append('custom_warehouse_job_record')

    condns['outstanding_amount'] = ['>', 0]

    invoices = frappe.get_all(
        "Sales Invoice",
        filters=condns,
        fields=fields,
        order_by='posting_date',
    )

    job_record_map = {}
    warehouse_job_record_map = {}

    if invoices:
        job_record_names = list({inv.get('custom_job_record') for inv in invoices if inv.get('custom_job_record')})
        warehouse_job_record_names = list({inv.get('custom_warehouse_job_record') for inv in invoices if inv.get('custom_warehouse_job_record')})

        if job_record_names and frappe.db.exists('DocType', 'Job Record') and frappe.get_meta('Job Record').has_field('custom_blawb_no'):
            for jr in frappe.get_all('Job Record', filters={'name': ['in', job_record_names]}, fields=['name', 'custom_blawb_no', 'custom_pobl_no']):
                job_record_map[jr.name] = jr

        if warehouse_job_record_names and frappe.db.exists('DocType', 'Warehouse Job Record') and frappe.get_meta('Warehouse Job Record').has_field('custom_blawb_no'):
            for wjr in frappe.get_all('Warehouse Job Record', filters={'name': ['in', warehouse_job_record_names]}, fields=['name', 'custom_blawb_no', 'custom_pobl_no']):
                warehouse_job_record_map[wjr.name] = wjr

    if invoices:
        as_of_date = today()
    
        gl_balance = get_gl_balance(
            filters.customer,
            invoices[0].company         
        )

        
        ageing_buckets = {
            "ageing_30": 0, "ageing_60": 0, "ageing_90": 0,
            "ageing_120": 0, "ageing_150": 0, "ageing_180": 0,
            "ageing_plus": 0
        }

        total_amt = sum(flt(inv.get("grand_total", 0)) for inv in invoices)
        total_os = sum(flt(inv.get("outstanding_amount", 0)) for inv in invoices)

        running_balance = total_os
        running_total = 0 

        for idx, invoice in enumerate(invoices):
            posting_date = invoice.get("posting_date")
            amount = flt(invoice.get("grand_total", 0))
            os_amount = flt(invoice.get("outstanding_amount", 0))

            invoice["narration"] = (
                invoice.get("custom_job_record")
                or invoice.get("custom_warehouse_job_record")
                or ""
            )
            job_ref = job_record_map.get(invoice.get("custom_job_record")) or warehouse_job_record_map.get(invoice.get("custom_warehouse_job_record"))
            invoice["bl_awb_no"] = job_ref.get("custom_blawb_no") if job_ref else ""
            invoice["po_bl_no"] = job_ref.get("custom_pobl_no") if job_ref else ""

            invoice["amount"] = amount
            invoice["os_amount"] = os_amount
            invoice["balance"] = running_balance

            running_balance -= os_amount 
            running_total += os_amount 
            invoice["running_total"] = running_total  

            if posting_date:
                age = (getdate(as_of_date) - getdate(posting_date)).days
                invoice["ageing"] = age
            else:
                invoice["ageing"] = ""

            if idx == 0 and address_display:
                invoice["primary_address"] = address_display

            amt = flt(invoice.get("outstanding_amount", 0))
            if age < 30:
                ageing_buckets["ageing_30"] += amt
            elif age < 60:
                ageing_buckets["ageing_60"] += amt
            elif age < 90:
                ageing_buckets["ageing_90"] += amt
            elif age < 120:
                ageing_buckets["ageing_120"] += amt
            elif age < 150:
                ageing_buckets["ageing_150"] += amt
            elif age < 180:
                ageing_buckets["ageing_180"] += amt
            else:
                ageing_buckets["ageing_plus"] += amt

        data.extend(invoices)

        balance_row = {
            "posting_date": "",
            "name": "",           
            "amount": total_amt,
            "os_amount": total_os,
            "balance": total_os,
            "gl_balance": gl_balance,
            "running_total": running_total,  
            "ageing": "",
            "ageing_30": ageing_buckets["ageing_30"],
            "ageing_60": ageing_buckets["ageing_60"],
            "ageing_90": ageing_buckets["ageing_90"],
            "ageing_120": ageing_buckets["ageing_120"],
            "ageing_150": ageing_buckets["ageing_150"],
            "ageing_180": ageing_buckets["ageing_180"],
            "ageing_plus": ageing_buckets["ageing_plus"],
            "amount_in_words": money_in_words(total_os, "SAR") if total_os else "",
            "primary_address": address_display,
            "customer": invoices[0].get("customer"),
            "customer_name": invoices[0].get("customer_name"),
        }
        data.append(balance_row)

        return columns, data

    return columns, []
