FROM postgres:16-alpine

# Scripts d'initialisation executes au premier demarrage de la base
# (uniquement si /var/lib/postgresql/data est vide).
COPY postgresql/init/*.sql /docker-entrypoint-initdb.d/
