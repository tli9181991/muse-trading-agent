from app.database import Store

if __name__ == "__main__":
    Store().migrate()
    print("Database schema is current.")