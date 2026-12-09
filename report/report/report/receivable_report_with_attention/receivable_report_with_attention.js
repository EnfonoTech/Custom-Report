frappe.query_reports["Receivable Report With Attention"] = {
    filters: [
        {
            fieldname: "customer",
            label: "Customer",
            fieldtype: "Link",
            options: "Customer",
            width: 150,
            on_change: function () {
                // The attention list depends on the customer, so a stale choice is dropped
                frappe.query_report.set_filter_value("attention", "");
                frappe.query_report.refresh();
            }
        },
        {
            fieldname: "from_date",
            label: "From Date",
            fieldtype: "Date",
            default: frappe.datetime.add_months(frappe.datetime.get_today(), -1)
        },
        {
            fieldname: "to_date",
            label: "To Date",
            fieldtype: "Date",
            default: frappe.datetime.get_today()
        },
        {
            fieldname: "attention",
            label: "Attention",
            fieldtype: "Link",
            options: "Contact",
            width: 150,
            get_query: function () {
                // Only contacts linked to the chosen customer; all contacts if none is chosen
                const customer = frappe.query_report.get_filter_value("customer");
                if (!customer) return {};
                return {
                    query: "frappe.contacts.doctype.contact.contact.contact_query",
                    filters: { link_doctype: "Customer", link_name: customer }
                };
            }
        }
    ]
};
