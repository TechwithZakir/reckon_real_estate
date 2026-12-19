"""Frappe/ERPNext installation checks for supported platform versions."""

import json
from importlib import import_module
from pathlib import Path

import frappe

SUPPORTED_MAJOR_VERSIONS = {"15", "16"}
APP_ROLES = (
    "Reckon Real Estate User",
    "Reckon Real Estate Manager",
)
APP_PRINT_FORMATS = (
    ("Sales Agreement", "sales_agreement"),
    ("Detailed Sales Agreement", "detailed_sales_agreement"),
)
APP_REPORTS = (
    "Accounting Reconciliation",
    "Budget vs Actual",
    "Collection Overdue",
    "Construction Dashboard",
    "Executive Dashboard",
    "Installment Due Collection Aging",
    "Project Profitability",
    "Property Ledger",
    "Unit Availability",
)
REQUIRED_DOCTYPES = (
    "Real Estate Project",
    "Real Estate Building",
    "Real Estate Floor",
    "Real Estate Unit",
    "Property Booking",
    "Installment Plan",
    "Installment Schedule",
    "Collection Entry",
    "Payment Allocation",
    "BOQ",
    "Contractor",
    "Contractor Work Order",
    "Measurement Sheet",
    "Running Bill",
    "Project Budget",
    "Sales Target",
    "Sales Commission",
    "Sales Agreement",
    "Land Parcel",
    "Land Owner",
    "JV Agreement",
    "JV Allocation",
    "Handover",
    "Snag",
    "Warranty",
    "Service Request",
    "Maintenance",
)
ERPNext_MASTER_DOCTYPES = (
    "Customer",
    "Company",
    "Project",
    "Cost Center",
    "Item",
    "Supplier",
    "Purchase Order",
    "Purchase Invoice",
    "Payment Entry",
    "Sales Invoice",
    "Material Request",
    "Purchase Receipt",
    "Stock Entry",
    "Journal Entry",
    "Budget",
)
LEGACY_MODULES = (
    "Reckon Property Management",
    "Reckon Sales",
    "Reckon Collection",
    "Reckon Reports",
)
REAL_ESTATE_LOGO_URL = "/assets/reckon_real_estate/images/real-estate.svg"


def _major_version(app_name):
    """Return an app's major version without adding a packaging dependency."""
    version = getattr(import_module(app_name), "__version__", "")
    major = str(version).split(".", 1)[0]
    if not major.isdigit():
        frappe.throw(f"Could not determine the {app_name.title()} version: {version!r}.")
    return major


def validate_supported_stack():
    """Require matching Frappe and ERPNext v15 or v16 installations."""
    frappe_major = _major_version("frappe")
    erpnext_major = _major_version("erpnext")

    if frappe_major not in SUPPORTED_MAJOR_VERSIONS:
        frappe.throw("Reckon Real Estate supports Frappe v15 and v16 only.")
    if erpnext_major not in SUPPORTED_MAJOR_VERSIONS:
        frappe.throw("Reckon Real Estate supports ERPNext v15 and v16 only.")
    if frappe_major != erpnext_major:
        frappe.throw(
            "Frappe and ERPNext must use the same major version "
            f"(found Frappe v{frappe_major}, ERPNext v{erpnext_major})."
        )

    return {"frappe": frappe_major, "erpnext": erpnext_major}


def before_install():
    """Stop a site installation early if its framework stack is unsupported."""
    validate_supported_stack()


def after_install():
    """Confirm that app schema sync created every Release 1 DocType."""
    ensure_app_roles()
    ensure_app_role_permissions()
    ensure_workspace_sidebar()
    ensure_desk_navigation()
    cleanup_legacy_modules()
    cleanup_legacy_reports()
    ensure_erpnext_custom_fields()
    ensure_home_analytics()
    ensure_agreement_print_formats()
    from reckon_real_estate.display_names import setup_display_names
    setup_display_names()
    validate_installation()


def after_migrate():
    """Recheck the schema after an app update or framework migration."""
    ensure_app_roles()
    ensure_app_role_permissions()
    ensure_workspace_sidebar()
    ensure_desk_navigation()
    cleanup_legacy_modules()
    cleanup_legacy_reports()
    ensure_erpnext_custom_fields()
    ensure_home_analytics()
    ensure_agreement_print_formats()
    from reckon_real_estate.display_names import setup_display_names
    setup_display_names()
    validate_installation()


def ensure_agreement_print_formats():
    """Restore missing shipped formats without overwriting site customizations."""
    for name, folder in APP_PRINT_FORMATS:
        if not frappe.db.exists("Print Format", name):
            frappe.reload_doc("reckon_real_estate", "print_format", folder, force=True)
    frappe.clear_cache(doctype="Sales Agreement")


def ensure_app_roles():
    """Create the Desk roles used to grant access to Real Estate features."""
    for role_name in APP_ROLES:
        if frappe.db.exists("Role", role_name):
            if not frappe.db.get_value("Role", role_name, "desk_access"):
                frappe.db.set_value("Role", role_name, "desk_access", 1)
            continue

        frappe.get_doc(
            {
                "doctype": "Role",
                "role_name": role_name,
                "desk_access": 1,
            }
        ).insert(ignore_permissions=True)


def ensure_app_role_permissions():
    """Grant the app roles access to all non-child Real Estate DocTypes.

    Role creation alone does not add entries to Role Permission Manager.  Use
    Custom DocPerm rows so this also repairs existing sites without editing or
    replacing the standard permissions shipped with each DocType.
    """
    from frappe.permissions import add_permission, update_permission_property

    permission_fields = (
        "select", "read", "write", "create", "delete", "submit", "cancel", "amend",
        "report", "export", "import", "share", "print", "email",
    )
    manager_permissions = set(permission_fields)
    user_permissions = {
        "select", "read", "write", "create", "submit", "report", "export", "print", "email",
    }

    for doctype in REQUIRED_DOCTYPES:
        if not frappe.db.exists("DocType", doctype):
            continue

        meta = frappe.get_meta(doctype)
        if meta.istable:
            continue

        for role, enabled_permissions in (
            ("Reckon Real Estate User", user_permissions),
            ("Reckon Real Estate Manager", manager_permissions),
        ):
            if not frappe.db.exists(
                "Custom DocPerm",
                {"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0},
            ):
                add_permission(doctype, role, 0)
            for permission in permission_fields:
                enabled = permission in enabled_permissions
                if permission in {"submit", "cancel", "amend"} and not meta.is_submittable:
                    enabled = False
                update_permission_property(
                    doctype, role, 0, permission, int(enabled), validate=False
                )

    ensure_app_report_roles()


def ensure_app_report_roles():
    """Allow both app roles to open every standard Real Estate report."""
    for report_name in APP_REPORTS:
        if not frappe.db.exists("Report", report_name):
            continue

        report = frappe.get_doc("Report", report_name)
        existing_roles = {row.role for row in report.roles}
        changed = False
        for role in APP_ROLES:
            if role not in existing_roles:
                report.append("roles", {"role": role})
                changed = True
        if changed:
            report.flags.ignore_permissions = True
            report.save()


SIDEBAR = "Real Estate"
# Frappe looks for the file at <app>/workspace_sidebar/<frappe.scrub(name)>.json.
SIDEBAR_FILE = Path(__file__).resolve().parents[1] / "workspace_sidebar" / "real_estate.json"


def workspace_sidebar_doc() -> dict:
    """The rail shipped in ``workspace_sidebar/real_estate.json``, minus links this site lacks.

    The file stays the single source of truth: frappe's orphan sweep deletes a standard
    Workspace Sidebar whose app has no such file, so the rail must not live only in code.
    """
    definition = json.loads(SIDEBAR_FILE.read_text(encoding="utf-8"))
    definition.pop("modified", None)
    definition["items"] = [
        item
        for item in definition["items"]
        if item["type"] != "Link" or frappe.db.exists(item["link_type"], item["link_to"])
    ]
    return definition


def ensure_workspace_sidebar():
    """Create the Real Estate rail from the shipped file.

    Nothing else loads it: frappe imports the file on migrate, but an install creates the
    Desktop Icon below first, and that icon links to this sidebar. Without the rail the
    icon fails link validation, which aborts install-app and rolls the app back out of
    installed_apps. Reading the file here means the icon always has its target.
    """
    if not frappe.db.exists("DocType", "Workspace Sidebar") or not SIDEBAR_FILE.exists():
        return
    definition = workspace_sidebar_doc()
    # Frappe v16 names a Workspace Sidebar from its title, which need not be the name
    # the file asks for, so look for both or a second rail gets inserted.
    existing = frappe.db.exists("Workspace Sidebar", SIDEBAR) or frappe.db.exists(
        "Workspace Sidebar", {"title": definition.get("title")}
    )
    if existing:
        sidebar = frappe.get_doc("Workspace Sidebar", existing)
        sidebar.set("items", definition["items"])
        sidebar.title = definition.get("title") or sidebar.title
        if definition.get("header_icon"):
            sidebar.header_icon = definition["header_icon"]
        sidebar.save(ignore_permissions=True)
    else:
        frappe.get_doc(definition).insert(ignore_permissions=True, ignore_links=True)


def ensure_desk_navigation():
    """Keep one Real Estate Desktop Icon after a migration.

    Frappe preserves existing standard Desktop Icon rows and user layouts.  Older
    installations can therefore retain the app-screen launcher in addition to
    the workspace launcher. Remove that obsolete app-named row, then update the
    workspace icon so the Desk template renders the SVG image branch.
    """
    if not frappe.db.exists("DocType", "Desktop Icon"):
        return

    app_icons = set(
        frappe.get_all(
            "Desktop Icon",
            filters={"app": "reckon_real_estate"},
            pluck="name",
        )
    )
    app_icons.update(
        frappe.get_all(
            "Desktop Icon",
            filters={"label": "Reckon Real Estate"},
            pluck="name",
        )
    )
    for name in app_icons:
        if name != "Real Estate":
            frappe.delete_doc("Desktop Icon", name, force=True, ignore_permissions=True)

    # The icon links to the rail, so without it frappe raises LinkValidationError and the
    # whole install is rolled back. Better a site with no launcher than no app.
    if not frappe.db.exists("Workspace Sidebar", SIDEBAR):
        return

    values = {
        "label": "Real Estate",
        "app": "reckon_real_estate",
        "icon": "building-2",
        "logo_url": REAL_ESTATE_LOGO_URL,
        "icon_type": "Link",
        "link_to": "Real Estate",
        "link_type": "Workspace Sidebar",
        "hidden": 0,
        "standard": 1,
    }
    fields = {field.fieldname for field in frappe.get_meta("Desktop Icon").fields}
    values = {field: value for field, value in values.items() if field in fields}

    if frappe.db.exists("Desktop Icon", "Real Estate"):
        icon = frappe.get_doc("Desktop Icon", "Real Estate")
        icon.update(values)
        icon.flags.ignore_permissions = True
        icon.flags.ignore_mandatory = True
        icon.save()
    else:
        frappe.get_doc({"doctype": "Desktop Icon", "name": "Real Estate", **values}).insert(
            ignore_permissions=True
        )

    frappe.cache.delete_key("desktop_icons")
    frappe.cache.delete_key("bootinfo")


def ensure_home_analytics():
    """Create the native, permission-aware cards and charts used by the workspace."""
    def submitted(doctype):
        return json.dumps([[doctype, "docstatus", "=", 1, False]])
    real_estate_invoices = json.dumps(
        [
            ["Sales Invoice", "docstatus", "=", 1, False],
            ["Sales Invoice", "real_estate_booking", "is", "set", False],
        ]
    )

    number_cards = (
        {
            "label": "Total Booked Sales",
            "document_type": "Property Booking",
            "aggregate_function_based_on": "net_contract_value",
            "filters_json": submitted("Property Booking"),
            "color": "#2490EF",
        },
        {
            "label": "Total Collections",
            "document_type": "Collection Entry",
            "aggregate_function_based_on": "amount",
            "filters_json": submitted("Collection Entry"),
            "color": "#29CD42",
        },
        {
            "label": "Outstanding Receivables",
            "document_type": "Sales Invoice",
            "aggregate_function_based_on": "outstanding_amount",
            "filters_json": real_estate_invoices,
            "color": "#EC864B",
        },
    )
    for values in number_cards:
        _upsert_analytics_doc(
            "Number Card",
            values["label"],
            {
                **values,
                "type": "Document Type",
                "function": "Sum",
                "is_public": 1,
                "is_standard": 0,
                "show_percentage_stats": 1,
                "stats_time_interval": "Monthly",
                "dynamic_filters_json": "[]",
            },
        )

    charts = (
        {
            "chart_name": "Monthly Booked Sales",
            "document_type": "Property Booking",
            "based_on": "booking_date",
            "value_based_on": "net_contract_value",
            "filters_json": submitted("Property Booking"),
            "color": "#2490EF",
        },
        {
            "chart_name": "Monthly Collections",
            "document_type": "Collection Entry",
            "based_on": "collection_date",
            "value_based_on": "amount",
            "filters_json": submitted("Collection Entry"),
            "color": "#29CD42",
        },
    )
    for values in charts:
        _upsert_analytics_doc(
            "Dashboard Chart",
            values["chart_name"],
            {
                **values,
                "chart_type": "Sum",
                "timeseries": 1,
                "timespan": "Last Year",
                "time_interval": "Monthly",
                "type": "Line",
                "is_public": 1,
                "is_standard": 0,
                "show_values_over_chart": 1,
                "dynamic_filters_json": "[]",
            },
        )

    _register_workspace_analytics(
        [values["label"] for values in number_cards],
        [values["chart_name"] for values in charts],
    )


def _upsert_analytics_doc(doctype, name, values):
    """Keep an app-owned analytics definition current across migrations."""
    if frappe.db.exists(doctype, name):
        doc = frappe.get_doc(doctype, name)
        doc.update(values)
        doc.flags.ignore_permissions = True
        doc.save()
        return

    frappe.get_doc({"doctype": doctype, **values}).insert(ignore_permissions=True)


def _register_workspace_analytics(number_cards, charts):
    """Repair child-table registrations required for workspace widgets to render."""
    if not frappe.db.exists("Workspace", "Real Estate"):
        return

    workspace = frappe.get_doc("Workspace", "Real Estate")
    registered_cards = {row.number_card_name for row in workspace.number_cards}
    registered_charts = {row.chart_name for row in workspace.charts}

    for name in number_cards:
        if name not in registered_cards:
            workspace.append("number_cards", {"number_card_name": name, "label": name})
    for name in charts:
        if name not in registered_charts:
            workspace.append("charts", {"chart_name": name, "label": name})

    workspace.flags.ignore_permissions = True
    workspace.flags.ignore_links = True
    workspace.save()


def ensure_erpnext_custom_fields():
    """Add traceability links without replacing ERPNext accounting/stock DocTypes."""
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    common = {"read_only": 1, "no_copy": 0}
    custom_fields = {
        "Sales Invoice": [
            {**common, "fieldname": "sales_agreement", "label": "Sales Agreement", "fieldtype": "Link", "options": "Sales Agreement"},
            {**common, "fieldname": "installment_plan", "label": "Installment Plan", "fieldtype": "Link", "options": "Installment Plan"},
            {**common, "fieldname": "real_estate_booking", "label": "Property Booking", "fieldtype": "Link", "options": "Property Booking"},
            {**common, "fieldname": "real_estate_unit", "label": "Real Estate Unit", "fieldtype": "Link", "options": "Real Estate Unit"},
            {**common, "fieldname": "real_estate_project", "label": "Real Estate Project", "fieldtype": "Link", "options": "Real Estate Project"},
        ],
        "Payment Entry": [
            {**common, "fieldname": "collection_entry", "label": "Collection Entry", "fieldtype": "Link", "options": "Collection Entry"},
            {**common, "fieldname": "real_estate_booking", "label": "Property Booking", "fieldtype": "Link", "options": "Property Booking"},
            {**common, "fieldname": "real_estate_unit", "label": "Real Estate Unit", "fieldtype": "Link", "options": "Real Estate Unit"},
            {**common, "fieldname": "real_estate_project", "label": "Real Estate Project", "fieldtype": "Link", "options": "Real Estate Project"},
            {**common, "fieldname": "installment_plan", "label": "Installment Plan", "fieldtype": "Link", "options": "Installment Plan"},
        ],
        "Purchase Order": [
            {**common, "fieldname": "contractor_work_order", "label": "Contractor Work Order", "fieldtype": "Link", "options": "Contractor Work Order"},
            {**common, "fieldname": "real_estate_project", "label": "Real Estate Project", "fieldtype": "Link", "options": "Real Estate Project"},
            {**common, "fieldname": "boq", "label": "BOQ", "fieldtype": "Link", "options": "BOQ"},
        ],
        "Purchase Invoice": [
            {**common, "fieldname": "running_bill", "label": "Running Bill", "fieldtype": "Link", "options": "Running Bill"},
            {**common, "fieldname": "contractor_work_order", "label": "Contractor Work Order", "fieldtype": "Link", "options": "Contractor Work Order"},
            {**common, "fieldname": "real_estate_project", "label": "Real Estate Project", "fieldtype": "Link", "options": "Real Estate Project"},
            {**common, "fieldname": "boq", "label": "BOQ", "fieldtype": "Link", "options": "BOQ"},
        ],
        "Stock Entry": [
            {**common, "fieldname": "real_estate_project", "label": "Real Estate Project", "fieldtype": "Link", "options": "Real Estate Project"},
            {**common, "fieldname": "contractor_work_order", "label": "Contractor Work Order", "fieldtype": "Link", "options": "Contractor Work Order"},
            {**common, "fieldname": "boq", "label": "BOQ", "fieldtype": "Link", "options": "BOQ"},
        ],
        "Material Request": [
            {**common, "fieldname": "real_estate_project", "label": "Real Estate Project", "fieldtype": "Link", "options": "Real Estate Project"},
            {**common, "fieldname": "boq", "label": "BOQ", "fieldtype": "Link", "options": "BOQ"},
        ],
        "Purchase Receipt": [
            {**common, "fieldname": "real_estate_project", "label": "Real Estate Project", "fieldtype": "Link", "options": "Real Estate Project"},
            {**common, "fieldname": "contractor_work_order", "label": "Contractor Work Order", "fieldtype": "Link", "options": "Contractor Work Order"},
            {**common, "fieldname": "boq", "label": "BOQ", "fieldtype": "Link", "options": "BOQ"},
        ],
        "Journal Entry": [
            {**common, "fieldname": "real_estate_project", "label": "Real Estate Project", "fieldtype": "Link", "options": "Real Estate Project"},
            {**common, "fieldname": "real_estate_booking", "label": "Property Booking", "fieldtype": "Link", "options": "Property Booking"},
            {**common, "fieldname": "real_estate_unit", "label": "Real Estate Unit", "fieldtype": "Link", "options": "Real Estate Unit"},
        ],
    }
    create_custom_fields(custom_fields, update=True)


def cleanup_legacy_modules():
    """Remove empty module definitions created by pre-consolidation releases."""
    for module in LEGACY_MODULES:
        if frappe.db.get_value("Module Def", module, "app_name") != "reckon_real_estate":
            continue
        if frappe.db.exists("DocType", {"module": module}):
            continue
        frappe.delete_doc("Module Def", module, force=True, ignore_permissions=True)


def cleanup_legacy_reports():
    """Remove report records whose names cannot resolve to their app modules."""
    for report_name in (
        "Collection & Overdue",
        "Installment Due & Collection Aging",
        "Real Estate Project Profitability",
    ):
        if frappe.db.exists("Report", report_name):
            frappe.delete_doc("Report", report_name, force=True, ignore_permissions=True)


def validate_installation():
    """Verify custom schema and the ERPNext masters linked by this app."""
    stack = validate_supported_stack()
    missing_formats = [
        name for name, _ in APP_PRINT_FORMATS if not frappe.db.exists("Print Format", name)
    ]
    if missing_formats:
        frappe.throw(
            "Agreement print formats are missing. Run the site's migration or "
            "reckon_real_estate.setup.install.ensure_agreement_print_formats. "
            f"Missing: {', '.join(missing_formats)}"
        )
    missing = [doctype for doctype in REQUIRED_DOCTYPES if not frappe.db.exists("DocType", doctype)]
    if missing:
        frappe.throw(
            "Reckon Real Estate schema is incomplete. Run `bench --site <site> migrate`. "
            f"Missing DocTypes: {', '.join(missing)}"
        )
    missing_erpnext = [
        doctype for doctype in ERPNext_MASTER_DOCTYPES if not frappe.db.exists("DocType", doctype)
    ]
    if missing_erpnext:
        frappe.throw(
            "The required ERPNext master DocTypes are unavailable. "
            f"Missing: {', '.join(missing_erpnext)}"
        )
    return stack
