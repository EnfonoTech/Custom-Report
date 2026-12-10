import frappe
from frappe.utils import flt, getdate, money_in_words, today

# Sales Invoice link field -> (job doctype, attention fields in order of preference).
# Only the Job Record is used; Warehouse Job Record is deliberately left out.
JOB_LINKS = {
	"custom_job_record": ("Job Record", ("custom_attentions", "attentions", "attention")),
}

AGEING_LIMITS = (30, 60, 90, 120, 150, 180)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns = get_columns()
	invoices = get_invoices(filters)
	set_job_details(invoices)

	if filters.attention:
		invoices = [d for d in invoices if d.attention == filters.attention]

	if not invoices:
		return columns, []

	attention_names = set_attention_names(invoices)

	company = invoices[0].company
	currency = frappe.get_cached_value("Company", company, "default_currency")
	# The letter can name a customer even without the filter, if every invoice is theirs
	customers = {d.customer for d in invoices}
	customer = customers.pop() if len(customers) == 1 else None
	address = get_customer_address(customer)
	ageing_keys = [f"ageing_{limit}" for limit in AGEING_LIMITS] + ["ageing_plus"]
	ageing = dict.fromkeys(ageing_keys, 0)
	total_amount = running_total = 0

	for invoice in invoices:
		invoice.amount = flt(invoice.grand_total)
		invoice.os_amount = flt(invoice.outstanding_amount)
		total_amount += invoice.amount
		running_total += invoice.os_amount
		invoice.running_total = running_total
		invoice.currency = currency
		invoice.ageing = (getdate(today()) - getdate(invoice.posting_date)).days

		bucket = next(
			(f"ageing_{limit}" for limit in AGEING_LIMITS if invoice.ageing < limit),
			"ageing_plus",
		)
		ageing[bucket] += invoice.os_amount

	total_row = frappe._dict(
		posting_date="",
		name="",
		amount=total_amount,
		os_amount=running_total,
		running_total=running_total,
		ageing="",
		currency=currency,
		customer=customer,
		customer_name=invoices[0].customer_name if customer else "",
		primary_address=address,
		attention_names=attention_names,
		amount_in_words=money_in_words(running_total, currency),
		# The ledger balance is per customer, so it is meaningless for one attention's subset
		gl_balance=get_gl_balance(filters.customer, company)
		if filters.customer and not filters.attention
		else None,
		**ageing,
	)

	return columns, invoices + [total_row]


def get_columns():
	def currency_column(fieldname, label):
		return {"fieldname": fieldname, "label": label, "fieldtype": "Currency", "options": "currency", "width": 150}

	return [
		{"fieldname": "posting_date", "label": "Date", "fieldtype": "Date", "width": 110},
		{"fieldname": "name", "label": "Voucher No", "fieldtype": "Link", "options": "Sales Invoice", "width": 180},
		{"fieldname": "cost_center", "label": "Branch", "fieldtype": "Link", "options": "Cost Center", "width": 160},
		{"fieldname": "narration", "label": "Narration", "fieldtype": "Data", "width": 180},
		{"fieldname": "attention_name", "label": "Attention", "fieldtype": "Data", "width": 180},
		currency_column("amount", "Total Amount"),
		currency_column("os_amount", "O/S Amount"),
		currency_column("running_total", "Running Total"),
		{"fieldname": "ageing", "label": "Ageing", "fieldtype": "Int", "width": 90},
	]


def get_invoices(filters):
	conditions = {"docstatus": 1, "outstanding_amount": [">", 0]}

	if filters.customer:
		conditions["customer"] = filters.customer

	if filters.from_date and filters.to_date:
		conditions["posting_date"] = ["between", [filters.from_date, filters.to_date]]
	elif filters.from_date:
		conditions["posting_date"] = [">=", filters.from_date]
	elif filters.to_date:
		conditions["posting_date"] = ["<=", filters.to_date]

	meta = frappe.get_meta("Sales Invoice")
	fields = [
		"name", "posting_date", "grand_total", "outstanding_amount",
		"cost_center", "customer", "customer_name", "company",
	]
	fields += [fieldname for fieldname in JOB_LINKS if meta.has_field(fieldname)]

	return frappe.get_all(
		"Sales Invoice", filters=conditions, fields=fields, order_by="posting_date, name"
	)


def set_job_details(invoices):
	"""Narration is the linked job record; attention is read from that same record."""
	attention_map = {}

	for link_field, (doctype, candidates) in JOB_LINKS.items():
		names = list({d.get(link_field) for d in invoices if d.get(link_field)})
		if not names or not frappe.db.exists("DocType", doctype):
			continue

		meta = frappe.get_meta(doctype)
		fields = [fieldname for fieldname in candidates if meta.has_field(fieldname)]
		if not fields:
			continue

		for job in frappe.get_all(doctype, filters={"name": ["in", names]}, fields=["name", *fields]):
			attention_map[(link_field, job.name)] = next(
				(job.get(fieldname) for fieldname in fields if job.get(fieldname)), None
			)

	for invoice in invoices:
		link_field = next((fieldname for fieldname in JOB_LINKS if invoice.get(fieldname)), None)
		invoice.narration = invoice.get(link_field) if link_field else ""
		invoice.attention = attention_map.get((link_field, invoice.narration)) or ""


def set_attention_names(invoices):
	"""Add the contact name to each row and return the distinct names as one string."""
	ids = list({d.attention for d in invoices if d.attention})
	full_names = {}
	if ids:
		full_names = dict(
			frappe.get_all(
				"Contact", filters={"name": ["in", ids]}, fields=["name", "full_name"], as_list=True
			)
		)

	for invoice in invoices:
		# An attention that is not a Contact (older free text) is shown as it is
		invoice.attention_name = full_names.get(invoice.attention) or invoice.attention

	return ", ".join(dict.fromkeys(d.attention_name for d in invoices if d.attention_name))


def get_customer_address(customer):
	if not customer:
		return None

	address_name = frappe.db.get_value(
		"Dynamic Link",
		{"link_doctype": "Customer", "link_name": customer, "parenttype": "Address"},
		"parent",
	)
	if not address_name:
		return None

	from frappe.contacts.doctype.address.address import get_address_display

	return get_address_display(frappe.get_doc("Address", address_name).as_dict())


def get_gl_balance(customer, company):
	result = frappe.db.sql(
		"""
		SELECT SUM(debit) - SUM(credit)
		FROM `tabGL Entry`
		WHERE party_type = 'Customer'
			AND party = %(customer)s
			AND account = %(account)s
			AND is_cancelled = 0
		""",
		{
			"customer": customer,
			"account": frappe.get_cached_value("Company", company, "default_receivable_account"),
		},
	)
	return flt(result[0][0], 2)
