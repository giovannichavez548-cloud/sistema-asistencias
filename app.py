import base64
import io
import os
import re
import secrets
import sqlite3
from datetime import datetime

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
import qrcode

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'clave_secreta_proyecto_limpio')

GRUPOS_VALIDOS = [
    '101', '102', '103', '104', '105',
    '301', '302', '303', '304', '305',
    '501', '502', '503', '504', '505',
]

DOMINIO_ALUMNO = '@soycesitem'
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'database.db')


def obtener_semestre(fecha_dt):
    """Calcula etiqueta de semestre a partir de una fecha."""
    anio = fecha_dt.year
    mes = fecha_dt.month
    if mes >= 8:
        return f'{anio}-2'
    if mes == 1:
        return f'{anio - 1}-2'
    return f'{anio}-1'


def correo_alumno_valido(correo):
    """Solo acepta cuentas de alumno que terminen en @soycesitem."""
    if not correo:
        return False
    correo_limpio = correo.strip().lower()
    return bool(re.match(r'^[^@\s]+@soycesitem$', correo_limpio))


def enviar_notificacion_padre(telefono, mensaje):
    """Gancho para enviar aviso al teléfono del padre (WhatsApp/SMS/API)."""
    print(f'[NOTIFICACIÓN PADRE -> {telefono}]: {mensaje}')
    return True


def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS alumnos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            matricula TEXT UNIQUE NOT NULL,
            grupo TEXT NOT NULL,
            numero_lista INTEGER NOT NULL,
            correo TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS docentes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            asignatura TEXT NOT NULL,
            correo TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS padres (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            telefono TEXT NOT NULL,
            correo TEXT UNIQUE NOT NULL,
            matricula_alumno TEXT NOT NULL,
            password TEXT NOT NULL,
            codigo_recuperacion TEXT,
            FOREIGN KEY (matricula_alumno) REFERENCES alumnos (matricula)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS asistencias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alumno_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            hora TEXT NOT NULL,
            semestre TEXT NOT NULL,
            FOREIGN KEY (alumno_id) REFERENCES alumnos (id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS notificaciones_padre (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            padre_id INTEGER NOT NULL,
            alumno_id INTEGER NOT NULL,
            telefono TEXT NOT NULL,
            mensaje TEXT NOT NULL,
            fecha TEXT NOT NULL,
            hora TEXT NOT NULL,
            semestre TEXT NOT NULL,
            FOREIGN KEY (padre_id) REFERENCES padres (id),
            FOREIGN KEY (alumno_id) REFERENCES alumnos (id)
        )
    ''')

    conn.commit()
    conn.close()


init_db()


@app.route('/')
def index():
    return render_template('index.html')


# --- ALUMNOS ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        correo = (request.form.get('correo') or '').strip().lower()
        password = request.form.get('password') or ''

        if not correo_alumno_valido(correo):
            flash(f'Solo se aceptan correos de alumno terminados en {DOMINIO_ALUMNO}.')
            return render_template('login_alumno.html', dominio=DOMINIO_ALUMNO)

        conn = get_db_connection()
        cursor = conn.cursor()
        alumno = cursor.execute(
            'SELECT * FROM alumnos WHERE LOWER(correo) = ? AND password = ?',
            (correo, password),
        ).fetchone()
        conn.close()

        if alumno:
            session.pop('docente_id', None)
            session.pop('padre_id', None)
            session.pop('admin_logged', None)
            session['alumno_id'] = alumno['id']
            return redirect(url_for('panel'))

        flash('Correo o contraseña incorrectos.')

    return render_template('login_alumno.html', dominio=DOMINIO_ALUMNO)


@app.route('/registro', methods=['GET', 'POST'])
def registro():
    if request.method == 'POST':
        nombre = (request.form.get('nombre') or '').strip()
        matricula = (request.form.get('matricula') or '').strip()
        grupo = (request.form.get('grupo') or '').strip()
        numero_lista_raw = (request.form.get('numero_lista') or '').strip()
        correo = (request.form.get('correo') or '').strip().lower()
        password = request.form.get('password') or ''

        if not correo_alumno_valido(correo):
            flash(f'El correo debe terminar obligatoriamente en {DOMINIO_ALUMNO}.')
            return render_template(
                'registro_alumno.html',
                grupos=GRUPOS_VALIDOS,
                dominio=DOMINIO_ALUMNO,
            )

        if grupo not in GRUPOS_VALIDOS:
            flash('Grupo no válido.')
            return render_template(
                'registro_alumno.html',
                grupos=GRUPOS_VALIDOS,
                dominio=DOMINIO_ALUMNO,
            )

        try:
            numero_lista = int(numero_lista_raw)
            if numero_lista <= 0:
                raise ValueError()
        except ValueError:
            flash('El número de lista debe ser un número entero positivo.')
            return render_template(
                'registro_alumno.html',
                grupos=GRUPOS_VALIDOS,
                dominio=DOMINIO_ALUMNO,
            )

        conn = get_db_connection()
        cursor = conn.cursor()

        existente_general = cursor.execute(
            'SELECT id FROM alumnos WHERE LOWER(correo) = ? OR matricula = ?',
            (correo, matricula),
        ).fetchone()
        if existente_general:
            conn.close()
            flash('El correo o el número de control ya están registrados.')
            return render_template(
                'registro_alumno.html',
                grupos=GRUPOS_VALIDOS,
                dominio=DOMINIO_ALUMNO,
            )

        existente_lista = cursor.execute(
            'SELECT id FROM alumnos WHERE grupo = ? AND numero_lista = ?',
            (grupo, numero_lista),
        ).fetchone()
        if existente_lista:
            conn.close()
            flash(f'El número de lista {numero_lista} ya está ocupado en el grupo {grupo}.')
            return render_template(
                'registro_alumno.html',
                grupos=GRUPOS_VALIDOS,
                dominio=DOMINIO_ALUMNO,
            )

        try:
            cursor.execute(
                '''
                INSERT INTO alumnos (nombre, matricula, grupo, numero_lista, correo, password)
                VALUES (?, ?, ?, ?, ?, ?)
                ''',
                (nombre, matricula, grupo, numero_lista, correo, password),
            )
            conn.commit()
            conn.close()
            flash('Cuenta creada con éxito. Inicia sesión.')
            return redirect(url_for('login'))
        except Exception:
            conn.close()
            flash('Error al registrar la cuenta.')

    return render_template(
        'registro_alumno.html',
        grupos=GRUPOS_VALIDOS,
        dominio=DOMINIO_ALUMNO,
    )


@app.route('/panel')
def panel():
    if 'alumno_id' not in session:
        return redirect(url_for('login'))

    semestre_filtro = (request.args.get('semestre') or obtener_semestre(datetime.now())).strip()

    conn = get_db_connection()
    cursor = conn.cursor()
    alumno = cursor.execute(
        'SELECT * FROM alumnos WHERE id = ?', (session['alumno_id'],)
    ).fetchone()

    semestres_disp = [
        row['semestre']
        for row in cursor.execute(
            'SELECT DISTINCT semestre FROM asistencias WHERE alumno_id = ? ORDER BY semestre DESC',
            (alumno['id'],),
        ).fetchall()
    ]
    if semestre_filtro not in semestres_disp:
        semestres_disp.insert(0, semestre_filtro)

    registros = cursor.execute(
        '''
        SELECT fecha, hora, semestre
        FROM asistencias
        WHERE alumno_id = ? AND semestre = ?
        ORDER BY fecha DESC, hora DESC
        ''',
        (alumno['id'], semestre_filtro),
    ).fetchall()
    conn.close()

    fechas_registradas = sorted({r['fecha'] for r in registros}, reverse=True)

    qr_img = qrcode.make(alumno['matricula'])
    buf = io.BytesIO()
    qr_img.save(buf, format='PNG')
    qr_base64 = base64.b64encode(buf.getvalue()).decode('utf-8')

    return render_template(
        'panel_alumno.html',
        alumno=alumno,
        qr_code=qr_base64,
        registros=registros,
        fechas_registradas=fechas_registradas,
        semestre_actual=semestre_filtro,
        semestres=semestres_disp,
    )


@app.route('/logout')
def logout():
    session.pop('alumno_id', None)
    return redirect(url_for('index'))


# --- PADRE ---
@app.route('/padre/login', methods=['GET', 'POST'])
def padre_login():
    if request.method == 'POST':
        correo = (request.form.get('correo') or '').strip().lower()
        password = request.form.get('password') or ''

        conn = get_db_connection()
        cursor = conn.cursor()
        padre = cursor.execute(
            'SELECT * FROM padres WHERE LOWER(correo) = ? AND password = ?',
            (correo, password),
        ).fetchone()
        conn.close()

        if padre:
            session.pop('alumno_id', None)
            session.pop('docente_id', None)
            session.pop('admin_logged', None)
            session['padre_id'] = padre['id']
            return redirect(url_for('padre_panel'))

        flash('Correo o contraseña incorrectos.')

    return render_template('login_padre.html')


@app.route('/padre/registro', methods=['GET', 'POST'])
def padre_registro():
    if request.method == 'POST':
        nombre = (request.form.get('nombre') or '').strip()
        telefono = re.sub(r'[^\d+]', '', (request.form.get('telefono') or '').strip())
        correo = (request.form.get('correo') or '').strip().lower()
        matricula_alumno = (request.form.get('matricula_alumno') or '').strip()
        password = request.form.get('password') or ''

        if not all([nombre, telefono, correo, matricula_alumno, password]):
            flash('Completa todos los campos, incluyendo el número de teléfono.')
            return render_template('registro_padre.html')

        if len(re.sub(r'\D', '', telefono)) < 10:
            flash('Ingresa un número de teléfono válido.')
            return render_template('registro_padre.html')

        conn = get_db_connection()
        cursor = conn.cursor()

        alumno = cursor.execute(
            'SELECT id, nombre, matricula FROM alumnos WHERE matricula = ?',
            (matricula_alumno,),
        ).fetchone()
        if not alumno:
            conn.close()
            flash('No se encontró un alumno con esa matrícula.')
            return render_template('registro_padre.html')

        existente = cursor.execute(
            'SELECT id FROM padres WHERE LOWER(correo) = ?', (correo,)
        ).fetchone()
        if existente:
            conn.close()
            flash('Ese correo ya está registrado.')
            return render_template('registro_padre.html')

        try:
            cursor.execute(
                '''
                INSERT INTO padres (nombre, telefono, correo, matricula_alumno, password)
                VALUES (?, ?, ?, ?, ?)
                ''',
                (nombre, telefono, correo, matricula_alumno, password),
            )
            conn.commit()
            conn.close()
            flash('Registro creado con éxito. Ya puedes iniciar sesión.')
            return redirect(url_for('padre_login'))
        except Exception:
            conn.close()
            flash('Error al registrar la cuenta.')

    return render_template('registro_padre.html')


@app.route('/padre/recuperar', methods=['GET', 'POST'])
def padre_recuperar():
    codigo_generado = None
    correo_enviado = ''

    if request.method == 'POST':
        accion = request.form.get('accion') or 'solicitar'
        correo = (request.form.get('correo') or '').strip().lower()
        correo_enviado = correo

        conn = get_db_connection()
        cursor = conn.cursor()
        padre = cursor.execute(
            'SELECT * FROM padres WHERE LOWER(correo) = ?', (correo,)
        ).fetchone()

        if not padre:
            conn.close()
            flash('No existe una cuenta de padre con ese correo.')
            return render_template('recuperar_padre.html', correo=correo_enviado)

        if accion == 'solicitar':
            codigo = secrets.token_hex(3).upper()
            cursor.execute(
                'UPDATE padres SET codigo_recuperacion = ? WHERE id = ?',
                (codigo, padre['id']),
            )
            conn.commit()
            conn.close()
            codigo_generado = codigo
            flash('Código generado. Úsalo abajo para establecer tu nueva contraseña.')
        else:
            codigo_ingresado = (request.form.get('codigo') or '').strip().upper()
            nueva_password = request.form.get('nueva_password') or ''

            if not codigo_ingresado or not nueva_password:
                conn.close()
                flash('Completa el código y la nueva contraseña.')
                return render_template('recuperar_padre.html', correo=correo_enviado)

            if padre['codigo_recuperacion'] != codigo_ingresado:
                conn.close()
                flash('Código inválido.')
                return render_template('recuperar_padre.html', correo=correo_enviado)

            cursor.execute(
                'UPDATE padres SET password = ?, codigo_recuperacion = NULL WHERE id = ?',
                (nueva_password, padre['id']),
            )
            conn.commit()
            conn.close()
            flash('Contraseña actualizada. Inicia sesión.')
            return redirect(url_for('padre_login'))

    return render_template(
        'recuperar_padre.html',
        codigo_generado=codigo_generado,
        correo=correo_enviado,
    )


@app.route('/padre/panel')
def padre_panel():
    if 'padre_id' not in session:
        return redirect(url_for('padre_login'))

    semestre_filtro = (request.args.get('semestre') or obtener_semestre(datetime.now())).strip()

    conn = get_db_connection()
    cursor = conn.cursor()

    padre = cursor.execute(
        'SELECT * FROM padres WHERE id = ?', (session['padre_id'],)
    ).fetchone()
    if not padre:
        session.pop('padre_id', None)
        conn.close()
        return redirect(url_for('padre_login'))

    alumno = cursor.execute(
        'SELECT * FROM alumnos WHERE matricula = ?', (padre['matricula_alumno'],)
    ).fetchone()

    semestres_disp = [
        row['semestre']
        for row in cursor.execute(
            'SELECT DISTINCT semestre FROM asistencias WHERE alumno_id = ? ORDER BY semestre DESC',
            (alumno['id'],),
        ).fetchall()
    ]
    if semestre_filtro not in semestres_disp:
        semestres_disp.insert(0, semestre_filtro)

    asistencias = cursor.execute(
        '''
        SELECT fecha, hora, semestre
        FROM asistencias
        WHERE alumno_id = ? AND semestre = ?
        ORDER BY fecha DESC, hora DESC
        ''',
        (alumno['id'], semestre_filtro),
    ).fetchall()

    notificaciones = cursor.execute(
        '''
        SELECT mensaje, fecha, hora, semestre
        FROM notificaciones_padre
        WHERE padre_id = ? AND semestre = ?
        ORDER BY id DESC
        ''',
        (padre['id'], semestre_filtro),
    ).fetchall()
    conn.close()

    fechas_registradas = sorted({r['fecha'] for r in asistencias}, reverse=True)

    return render_template(
        'panel_padre.html',
        padre=padre,
        alumno=alumno,
        asistencias=asistencias,
        fechas_registradas=fechas_registradas,
        notificaciones=notificaciones,
        semestre_actual=semestre_filtro,
        semestres=semestres_disp,
    )


@app.route('/padre/logout')
def padre_logout():
    session.pop('padre_id', None)
    return redirect(url_for('index'))


# --- DOCENTES ---
@app.route('/docente/login', methods=['GET', 'POST'])
def docente_login():
    if request.method == 'POST':
        correo = (request.form.get('correo') or '').strip()
        password = request.form.get('password') or ''
        conn = get_db_connection()
        cursor = conn.cursor()
        docente = cursor.execute(
            'SELECT * FROM docentes WHERE correo = ? AND password = ?', (correo, password)
        ).fetchone()
        conn.close()
        if docente:
            session.pop('alumno_id', None)
            session.pop('padre_id', None)
            session.pop('admin_logged', None)
            session['docente_id'] = docente['id']
            session['docente_nombre'] = docente['nombre']
            session['docente_materia'] = docente['asignatura']
            return redirect(url_for('docente_panel'))
        flash('Correo o contraseña incorrectos.')
    return render_template('login_docente.html')


@app.route('/docente/registro', methods=['GET', 'POST'])
def docente_registro():
    if request.method == 'POST':
        nombre = (request.form.get('nombre') or '').strip()
        asignatura = (request.form.get('asignatura') or '').strip()
        correo = (request.form.get('correo') or '').strip()
        password = request.form.get('password') or ''

        conn = get_db_connection()
        cursor = conn.cursor()
        existente = cursor.execute(
            'SELECT id FROM docentes WHERE correo = ?', (correo,)
        ).fetchone()
        if existente:
            conn.close()
            flash('El correo ya está registrado.')
            return render_template('registro_docente.html')

        try:
            cursor.execute(
                'INSERT INTO docentes (nombre, asignatura, correo, password) VALUES (?, ?, ?, ?)',
                (nombre, asignatura, correo, password),
            )
            conn.commit()
            conn.close()
            flash('Cuenta creada con éxito. Inicia sesión.')
            return redirect(url_for('docente_login'))
        except Exception:
            conn.close()
            flash('Error al registrar la cuenta.')
    return render_template('registro_docente.html')


@app.route('/docente/panel', methods=['GET', 'POST'])
def docente_panel():
    if 'docente_id' not in session:
        return redirect(url_for('docente_login'))

    conn = get_db_connection()
    cursor = conn.cursor()

    grupo_seleccionado = (
        request.form.get('grupo') or request.args.get('grupo') or '305'
    ).strip()
    semestre_seleccionado = (
        request.form.get('semestre')
        or request.args.get('semestre')
        or obtener_semestre(datetime.now())
    ).strip()
    busqueda_lista = (
        request.form.get('busqueda_lista') or request.args.get('busqueda_lista') or ''
    ).strip()

    semestres_disp = [
        row['semestre']
        for row in cursor.execute('SELECT DISTINCT semestre FROM asistencias ORDER BY semestre DESC').fetchall()
    ]
    if semestre_seleccionado not in semestres_disp:
        semestres_disp.insert(0, semestre_seleccionado)

    query = '''
        SELECT
            a.id,
            a.nombre,
            a.matricula,
            a.grupo,
            a.numero_lista,
            MAX(s.fecha) AS ultima_fecha,
            MAX(s.hora) AS ultima_hora,
            COUNT(DISTINCT s.fecha) AS total_asistencias
        FROM alumnos a
        LEFT JOIN asistencias s
            ON a.id = s.alumno_id AND s.semestre = ?
        WHERE a.grupo = ?
    '''
    params = [semestre_seleccionado, grupo_seleccionado]

    if busqueda_lista:
        query += ' AND a.numero_lista = ?'
        params.append(busqueda_lista)

    query += ' GROUP BY a.id ORDER BY a.numero_lista ASC'

    alumnos_lista = cursor.execute(query, params).fetchall()
    conn.close()

    return render_template(
        'docente.html',
        grupos=GRUPOS_VALIDOS,
        alumnos=alumnos_lista,
        grupo_actual=grupo_seleccionado,
        semestre_actual=semestre_seleccionado,
        semestres=semestres_disp,
        asignatura=session.get('docente_materia'),
        busqueda_lista=busqueda_lista,
    )


@app.route('/docente/logout')
def docente_logout():
    session.pop('docente_id', None)
    session.pop('docente_nombre', None)
    session.pop('docente_materia', None)
    return redirect(url_for('index'))


# --- ADMINISTRADOR / ESCÁNER ---
@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        correo = (request.form.get('correo') or '').strip()
        password = request.form.get('password') or ''
        if correo == 'administrador_@gmail.com' and password == '1234567':
            session.pop('alumno_id', None)
            session.pop('docente_id', None)
            session.pop('padre_id', None)
            session['admin_logged'] = True
            return redirect(url_for('admin_escaner'))
        flash('Credenciales incorrectas.')
    return render_template('login_admin.html')


@app.route('/admin/escaner')
def admin_escaner():
    if not session.get('admin_logged'):
        return redirect(url_for('admin_login'))
    return render_template('escaner.html')


@app.route('/api/registrar-asistencia', methods=['POST'])
def registrar_asistencia():
    if not session.get('admin_logged'):
        return jsonify({'success': False, 'message': 'No autorizado'}), 401

    data = request.get_json(silent=True) or {}
    qr_data = (data.get('qr_data') or '').strip()
    if not qr_data:
        return jsonify({'success': False, 'message': 'QR inválido'}), 400

    conn = get_db_connection()
    cursor = conn.cursor()
    alumno = cursor.execute(
        'SELECT * FROM alumnos WHERE matricula = ?', (qr_data,)
    ).fetchone()
    if not alumno:
        conn.close()
        return jsonify({'success': False, 'message': f'Alumno no encontrado ({qr_data})'}), 404

    ahora = datetime.now()
    fecha = ahora.strftime('%Y-%m-%d')
    hora = ahora.strftime('%H:%M:%S')
    semestre = obtener_semestre(ahora)

    try:
        cursor.execute(
            'INSERT INTO asistencias (alumno_id, fecha, hora, semestre) VALUES (?, ?, ?, ?)',
            (alumno['id'], fecha, hora, semestre),
        )

        padres = cursor.execute(
            'SELECT id, nombre, telefono FROM padres WHERE matricula_alumno = ?',
            (alumno['matricula'],),
        ).fetchall()

        mensaje = (
            f"Aviso escolar: {alumno['nombre']} (matrícula {alumno['matricula']}) "
            f"ingresó el {fecha} a las {hora} (semestre {semestre})."
        )
        notificados = []

        for padre in padres:
            enviar_notificacion_padre(padre['telefono'], mensaje)
            cursor.execute(
                '''
                INSERT INTO notificaciones_padre (padre_id, alumno_id, telefono, mensaje, fecha, hora, semestre)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ''',
                (padre['id'], alumno['id'], padre['telefono'], mensaje, fecha, hora, semestre),
            )
            notificados.append(padre['telefono'])

        conn.commit()
        conn.close()
        return jsonify({
            'success': True,
            'alumno': {'nombre': alumno['nombre'], 'hora': hora, 'semestre': semestre},
            'notificados': notificados,
        })
    except Exception as e:
        conn.close()
        return jsonify({'success': False, 'message': str(e)}), 500


@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_logged', None)
    return redirect(url_for('index'))


if __name__ == '__main__':
    app.run(debug=True, port=5000)