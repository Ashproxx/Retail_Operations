"""Compatibility entry point for scripts using the original two-method reader."""

from app.specialists.employees import EmployeeAgent
from app.specialists.projects import ProjectAgent


class Operations:
    def __init__(self, path, sha256, client_grants, private_key=None):
        self.employee_agent = EmployeeAgent(path, sha256, client_grants, private_key)
        try:
            self.project_agent = ProjectAgent(path, sha256, client_grants)
        except Exception:
            self.employee_agent.close()
            raise
        self.employees = self.employee_agent.run
        self.projects = self.project_agent.run
        self.as_of = self.employee_agent.as_of
        self.fingerprint = self.employee_agent.fingerprint
        self.engine = self.employee_agent.engine

    def close(self):
        self.employee_agent.close()
        self.project_agent.close()
