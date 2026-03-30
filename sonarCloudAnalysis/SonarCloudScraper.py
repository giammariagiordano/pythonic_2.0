import os
import shutil
import stat
import subprocess
from git import Repo
from sonarqube import SonarCloudClient  # ← importa dal package PyPI ufficiale


class SonarCloudScraper:
    def __init__(self, token: str, host: str):
        self.token = token
        self.host = host.rstrip("/")
        # Firma corretta del client
        self.sonar = SonarCloudClient(sonarqube_url=self.host, token=self.token)

    def create_project(self, project_key: str, project_name: str, organization_name: str):
        # Usa SEMPRE parametri nominali
        return self.sonar.projects.create_project(
            project=project_key,
            name=project_name,
            organization=organization_name,
            visibility="public",  # opzionale
        )

    def run_analysis(self, repo: str, directory: str, organization_name: str, project_key: str):
        # Pulisci/ricrea directory
        if os.path.exists(directory):
            for root, dirs, files in os.walk(directory):
                for d in dirs:
                    os.chmod(os.path.join(root, d), stat.S_IRWXU)
                for f in files:
                    os.chmod(os.path.join(root, f), stat.S_IRWXU)
            shutil.rmtree(directory)
        os.makedirs(directory, exist_ok=True)

        # Clona repo
        Repo.clone_from(repo, directory)

        # Comando scanner (niente shell=True; passa organization + token)
        cmd = [
            "sonar-scanner",
            f"-Dsonar.host.url={self.host}",
            f"-Dsonar.token={self.token}",
            f"-Dsonar.organization={organization_name}",
            f"-Dsonar.projectKey={project_key}",
            "-Dsonar.sources=.",
            "-Dsonar.inclusions=**/*.py",
            "-Dsonar.c.file.suffixes=-",
            "-Dsonar.cpp.file.suffixes=-",
            "-Dsonar.objc.file.suffixes=-",
        ]
        print("Eseguo:", " ".join(cmd))
        subprocess.check_call(cmd, cwd=directory)

    def get_results(self, project_key: str):
        metrics = self.sonar.metrics.search_metrics()
        metric_keys = [m["key"] for m in metrics]
        measures = self.sonar.measures.get_component_with_specified_measures(
            component=project_key,
            metricKeys=",".join(metric_keys),
        )
        measures_dict = {}
        for m in measures.get("component", {}).get("measures", []):
            key = m.get("metric")
            val = m.get("value", m.get("periods", m.get("history", None)))
            measures_dict[key] = val
        for k in ("last_commit_date", "ncloc_language_distribution", "quality_profiles"):
            measures_dict.pop(k, None)
        return measures_dict