-- Executed only when the optional Docker volume is initialized.
\getenv writer_password WRITER_PASSWORD
CREATE ROLE sepwatch_writer LOGIN PASSWORD :'writer_password';
