-- Reversa de 021: quita la señal (y sus marcas en los eventos; los eventos se conservan).

BEGIN;

DELETE FROM event_signals WHERE signal_code = 'vehicle_stopped';
DELETE FROM signals WHERE code = 'vehicle_stopped';

COMMIT;
