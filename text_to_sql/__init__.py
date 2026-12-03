"""Text-to-SQL pipeline for measuring how metadata enrichment affects Execution Accuracy.

Components follow the order of the pipeline:

    metadata -> prompt -> generation -> execution -> evaluation -> experiment -> analysis

``database`` prepares the Sakila database and ``dataset`` loads the test questions and
reference SQL. See README.md for the full flow.
"""

__version__ = "1.0.0"
