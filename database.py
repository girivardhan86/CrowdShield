import os
import psycopg2
from psycopg2.extras import Json
from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).with_name(".env"))


def get_connection():
    url = os.getenv("DATABASE_URL")

    if not url:
        raise ValueError("DATABASE_URL not found")

    return psycopg2.connect(
        url,
        sslmode="require",
        connect_timeout=10
    )


def save_live_record(people, fps, alerts):
    conn = get_connection()

    try:
        with conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    INSERT INTO live_records
                    (people, fps, alerts)
                    VALUES (%s, %s, %s)
                """, (people, fps, Json(alerts)))
    finally:
        conn.close()

    print("Live record saved successfully")