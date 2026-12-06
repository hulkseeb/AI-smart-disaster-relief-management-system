import bcrypt
from app.db import execute

h = bcrypt.hashpw(b"admin123", bcrypt.gensalt(10)).decode()
execute("UPDATE app_user SET Password_Hash=%s", (h,))
print("Done. Every user now has the password: admin123")