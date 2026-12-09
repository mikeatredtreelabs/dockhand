"""The demo's users: one per role at Red Clay, one brand user per Red Clay brand, and an
admin at Harbor Point to show that the two 3PLs never see each other. All invented.

They share one password, read from DEMO_USER_PASSWORD in .env (never written in code).
"""

from dockhand.warehouse import catalog

# (email, name, 3PL, role, brand)
DEMO_USERS = (
    ("admin@redclay.example", "Rosa Admin", catalog.THREEPL_ID, "admin", None),
    ("supervisor@redclay.example", "Sam Supervisor", catalog.THREEPL_ID, "supervisor", None),
    ("accounts@redclay.example", "Ava Accounts", catalog.THREEPL_ID, "account_manager", None),
    ("viewer@redclay.example", "Victor Viewer", catalog.THREEPL_ID, "viewer", None),
    *(
        (
            f"{brand.id}@brands.example",
            f"{brand.name} team",
            catalog.THREEPL_ID,
            "brand_user",
            brand.id,
        )
        for brand in catalog.BRANDS
    ),
    ("admin@harborpoint.example", "Hana Admin", catalog.OTHER_THREEPL_ID, "admin", None),
)
