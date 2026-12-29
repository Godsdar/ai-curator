"""Names of events. A topic is also the name of its queue."""

PROCESS_MATERIAL = "materials.process"
REVIEW_HOMEWORK = "homework.review"

# The scheduler creates a queue for each of them, the worker handles each of them.
ALL = (PROCESS_MATERIAL, REVIEW_HOMEWORK)
