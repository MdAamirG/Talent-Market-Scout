"""Known skills and their other spellings.

Used to merge names the model writes differently, and as the last-resort extractor when every
model fails. One and two letter spellings are matched with this exact case.
"""

ALIASES: dict[str, list[str]] = {
    "SQL": [],
    "Python": [],
    "R": [],
    "Excel": ["MS Excel", "MS-Excel", "Microsoft Excel", "Advanced Excel"],
    "Power BI": ["PowerBI", "Power-BI"],
    "Tableau": [],
    "Looker": [],
    "Qlik": ["QlikView", "Qlik Sense", "QlikSense"],
    "SAS": [],
    "SAP": [],
    "VBA": [],
    "ETL": [],
    "Statistics": [],
    "Machine Learning": ["ML"],
    "Salesforce": [],
    "PostgreSQL": ["Postgres"],
    "MySQL": [],
    "MongoDB": ["Mongo"],
    "Spark": ["Apache Spark", "PySpark"],
    "Hadoop": [],
    "AWS": ["Amazon Web Services"],
    "Azure": ["Microsoft Azure"],
    "Google Cloud": ["GCP"],
    "Docker": [],
    "Kubernetes": ["K8s"],
    "Git": [],
    "Linux": [],
    "Java": [],
    "JavaScript": ["JS"],
    "TypeScript": ["TS"],
    "C": [],
    "C++": [],
    "C#": ["C Sharp"],
    ".NET": ["ASP.NET", "DotNet", "Dot Net"],
    "Go": ["Golang"],
    "Rust": [],
    "PHP": [],
    "React": ["React.js", "ReactJS"],
    "Angular": ["AngularJS"],
    "Node.js": ["NodeJS", "Node JS"],
    "REST APIs": ["REST API", "RESTful"],
}

# The brief reports hard skills only; these are dropped even when the advert says them.
SOFT_SKILLS = {
    "analytical skills",
    "attention to detail",
    "collaboration",
    "communication",
    "communication skills",
    "interpersonal skills",
    "leadership",
    "problem solving",
    "problem-solving",
    "teamwork",
    "time management",
}
