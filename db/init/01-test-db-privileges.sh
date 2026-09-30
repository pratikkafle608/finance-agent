#!/bin/sh
# Lets the app user create/drop the test_<db> database Django's test runner uses.
# Runs only when the mysql_data volume is first initialised.
mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "GRANT ALL PRIVILEGES ON \`test_${MYSQL_DATABASE}\`.* TO '${MYSQL_USER}'@'%'; FLUSH PRIVILEGES;"
