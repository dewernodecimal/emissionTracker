from fastapi import APIRouter
from app.database import get_connection

router = APIRouter(tags=["Reference Data"])


@router.get("/factors", summary="List Emission Factors")
def get_emission_factors():
    """Return all seeded EPA/DEFRA emission factors from PostgreSQL."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT ef.factor_id, ds.source_name, ef.scope_category,
                       ef.category_name, ef.activity_type, ef.unit, ef.co2e_factor
                FROM emission_factors ef
                JOIN data_sources ds ON ef.source_id = ds.id
                ORDER BY ef.scope_category, ef.activity_type;
            """)
            rows = cur.fetchall()
        return [
            {
                "factor_id": r[0],
                "source": r[1],
                "scope_category": r[2],
                "category_name": r[3],
                "activity_type": r[4],
                "unit": r[5],
                "co2e_factor": float(r[6]),
            }
            for r in rows
        ]
    finally:
        conn.close()
