# Evidencia de la Evaluación 4

Registros de las pruebas que se describen en el informe. Todos corresponden a ejecuciones en un equipo local con datos ficticios. Se quitaron las rutas del computador y los valores de las cookies; lo demás es la salida original.

La evidencia de la Prueba 1 está en `beneficios/tests/ejecucion_prueba1.txt` y `beneficios/tests/cobertura_prueba1.txt`.

## Prueba 2: integración

`prueba2_integracion.txt` es la salida de los diez casos, ejecutados el 28 de noviembre de 2026 con `config.settings.testing`. Los mensajes 400, 403, 429 y 503 son respuestas que los casos provocan a propósito.

| Caso | Prueba automática |
|---|---|
| I01 Saldo | `test_workflows`: `test_account_owner_reads_balance_computed_from_persisted_movements` |
| I02 Movimientos | `test_workflows`: `test_filters_constrain_date_kind_and_pagination` |
| I03 Recuperación | `test_workflows`: `test_interrupted_balance_is_pending_without_zero_and_recovers_after_retry` |
| I04 Pago | `test_extension_flows`: `test_valid_payment_creates_one_own_debit_receipt_and_persisted_balance` |
| I05 Confirmación repetida | `test_extension_flows`: `test_same_payment_request_is_idempotent_and_does_not_debit_twice` |
| I06 Falla de bitácora | `test_extension_flows`: `test_database_audit_failure_rolls_back_payment_and_receipt_together` |
| I07 Registro de reporte | `test_support_followup`: `test_beneficiary_creates_report_and_can_only_read_own_reports` |
| I08 Estado de reporte | `test_support_followup`: `test_admin_filters_and_transitions_reports_without_overwriting_a_newer_state` |
| I09 Revisión de pago | `test_payment_review`: `test_ui_reviews_server_values_before_charge_and_ignores_changed_posted_fields` |
| I10 Verificación de servicio | `test_support_followup`: `test_verification_note_requires_restoration_and_preserves_the_first_record` |

## Prueba 3: sistema

`prueba3_recorridos.txt` es la salida de los recorridos S01 a S04 del 28 de noviembre de 2026. Se repite con:

```cmd
.venv\Scripts\python.exe scripts\recorridos_sistema.py
```

El perfil de carga (`scripts\perfil_carga.py`: 20 usuarios, una consulta cada 5 segundos, 600 segundos) se ejecutó **dos veces** el 28 de noviembre de 2026. Se conservan ambas mediciones con sus 2.400 muestras:

| | `prueba3_carga_medicion1.json` | `prueba3_carga_medicion2.json` |
|---|---|---|
| Condición | Con otras pruebas corriendo en el mismo computador | Sin otras pruebas en paralelo |
| Consultas completadas | 2.400 de 2.400 | 2.400 de 2.400 |
| Correctas | 2.399 (99,96 %) | 2.400 (100 %) |
| Fallidas | 1, por tiempo de espera (30 s) | 0 |
| Percentil 95 | 1.047 ms | 406 ms |
| Latencia media | 528,8 ms | 203,5 ms |
| Latencia máxima | 28.172 ms | 625 ms |
| RNF01 (al menos 99 % correctas) | Cumple | Cumple |
| RNF02 (percentil 95 de hasta 3.000 ms) | Cumple | Cumple |

En la primera medición, las consultas de más de 3 segundos se concentraron entre los segundos 300 y 343. La carga simultánea del computador es una explicación posible, pero no se midió por separado. El informe describe ambas mediciones y su captura corresponde a la segunda.

## Prueba 4: penetración

- `prueba4_zap/antes` y `prueba4_zap/despues`: reportes de OWASP ZAP 2.17.0 del 25 de noviembre de 2026, sin sesión, como beneficiario y como administrador. En `despues` están además las reglas de ataque ejecutadas.
- `prueba4_encabezados_antes.txt` y `prueba4_encabezados_despues.txt`: encabezados HTTP antes y después de corregir el hallazgo PP-01.
- `prueba4_tls.txt`: verificación de versiones de TLS y cifrados con OpenSSL 3.5.6.
- `prueba4_suite_217.txt`: suite completa después de la corrección.

`scripts\analisis_zap.py` es el script que dirigió el análisis. Para publicarlo se cambiaron la ubicación de los resultados, la lectura de la clave de la API (variable `ZAP_API_KEY`) y el origen de las cuentas de demostración. No se publican los archivos de sesión de ZAP, porque contienen cookies.

## Pruebas 5 y 6: autenticación y autorización

`prueba5_y_6_recorridos.txt` es la salida del 29 de noviembre de 2026: 13 casos de autenticación (65 comprobaciones) y 10 de autorización (42 comprobaciones), todos con el resultado esperado. Se repite con:

```cmd
.venv\Scripts\python.exe scripts\recorridos_acceso.py
```

`prueba5_y_6_control_negativo.txt` es una ejecución con la configuración alterada a propósito (`LOGIN_MAX_ATTEMPTS=10` y `SESSION_IDLE_SECONDS=1200`). El script señala las fallas en AU04 (bloqueo) y AU12 (inactividad), lo que confirma que las detecta.

`prueba5_y_6_suite_89.txt` es la salida de las 89 pruebas automáticas relacionadas con el acceso, las sesiones, las contraseñas y los permisos.

## Corrección OB-03 (30 de noviembre de 2026)

La Prueba 6 observó que el sistema redirigía al administrador que abría una página del beneficiario, pero no lo registraba. Se corrigió en `beneficios/security.py` y la protege `beneficios/tests/test_segregacion_admin.py`, que falla con el código anterior. El inicio (`/`) no se registra, porque ambos perfiles llegan ahí al ingresar.

- `ob03_correccion.txt`: prueba nueva y suite completa (220 pruebas, 90 % de cobertura).
- `ob03_recorridos_acceso.txt`: repetición de los recorridos AU01 a AU13 y AZ01 a AZ10.

No se repitieron el análisis con ZAP, la medición de rendimiento ni las pruebas con MySQL.
