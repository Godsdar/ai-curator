"""Loads all tables. Every process that uses the database imports this module.

Foreign keys connect tables of different modules. Without this import the worker would not know
the users table and would fail on the first material.
"""

import app.applications.models
import app.auth.models
import app.chat.models
import app.courses.models
import app.homework.models
import app.llm.tables
import app.materials.models
import app.messaging.models
import app.notifications.models
import app.telegram.models
import app.users.models  # noqa: F401
