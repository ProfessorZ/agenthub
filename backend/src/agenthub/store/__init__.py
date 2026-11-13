"""Board operations as plain functions over a SQLite connection.

Every function takes the acting participant and the current time explicitly,
which keeps the rules testable without a server or a real clock.
"""
