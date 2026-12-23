from datetime import datetime, timezone

class QualityLog:
    def __init__(self, run_id): self.run_id, self.rows = run_id, []
    def add(self, issue_type, record_id, unit_id, reason, disposition, **extra):
        self.rows.append({"run_id": self.run_id, "record_id": record_id, "unit_id": unit_id,
                          "issue_type": issue_type, "reason": reason, "processing_timestamp": datetime.now(timezone.utc),
                          "disposition": disposition, **extra})
    def summary(self):
        counts = {}
        for row in self.rows: counts[row["issue_type"]] = counts.get(row["issue_type"], 0) + 1
        return counts
