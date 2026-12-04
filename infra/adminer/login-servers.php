<?php
/**
 * Preconfigure Adminer with the PostgreSQL service using the pgsql driver
 * so developers do not have to manually switch away from MySQL or type hostnames.
 */
require_once('plugins/login-servers.php');

$pgHost = getenv('ADMINER_DEFAULT_SERVER') ?: 'postgres';
$pgLabel = getenv('ADMINER_POSTGRES_LABEL') ?: 'DocIntel PostgreSQL (postgres:5432)';

return new AdminerLoginServers([
    $pgLabel => [
        'server' => $pgHost,
        'driver' => 'pgsql',
    ],
]);
