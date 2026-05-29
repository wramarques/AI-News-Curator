-- Crée la base de données Airflow (metadata store).
-- Exécuté automatiquement au premier démarrage postgres si la base est vide.
SELECT 'CREATE DATABASE airflow OWNER buzz'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow')\gexec
