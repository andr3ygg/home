from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
import os
from sqlalchemy import text

app = Flask(__name__)
CORS(app)  # Permitir conexiones desde cualquier dispositivo

# Configurar base de datos SQLite
base_dir = os.path.abspath(os.path.dirname(__file__))
app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{os.path.join(base_dir, "cocina.db")}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

# ========== MODELOS ==========
class Producto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    categoria = db.Column(db.String(50), default='Otros')
    unidad = db.Column(db.String(20), default='unidad')
    cantidad_actual = db.Column(db.Float, default=0)
    cantidad_minima = db.Column(db.Float, default=1)
    ubicacion = db.Column(db.String(50), default='Alacena')
    tienda_compra = db.Column(db.String(80), nullable=True)
    fecha_caducidad = db.Column(db.String(20), nullable=True)
    
    def to_dict(self):
        return {
            'id': self.id,
            'nombre': self.nombre,
            'categoria': self.categoria,
            'unidad': self.unidad,
            'cantidad_actual': self.cantidad_actual,
            'cantidad_minima': self.cantidad_minima,
            'ubicacion': self.ubicacion,
            'tienda_compra': self.tienda_compra,
            'alerta': self.cantidad_actual <= self.cantidad_minima
        }

class Movimiento(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    producto_id = db.Column(db.Integer, db.ForeignKey('producto.id'))
    tipo = db.Column(db.String(20))  # 'entrada', 'salida', 'compra'
    cantidad = db.Column(db.Float)
    fecha = db.Column(db.String(30), default=lambda: datetime.utcnow().isoformat(timespec='seconds'))
    usuario = db.Column(db.String(20))  # 'ordenador' o 'movil'
    
class ListaCompra(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    producto_id = db.Column(db.Integer, db.ForeignKey('producto.id'))
    cantidad_pendiente = db.Column(db.Float)
    prioridad = db.Column(db.Integer, default=1)  # 1=normal, 2=urgente
    comprado = db.Column(db.Boolean, default=False)
    fecha_creacion = db.Column(db.String(30), default=lambda: datetime.utcnow().isoformat(timespec='seconds'))


def _safe_float(value, field_name):
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"'{field_name}' debe ser numérico")


def _get_json_data():
    data = request.get_json(silent=True)
    if not data:
        return None, (jsonify({'error': 'JSON inválido o ausente'}), 400)
    return data, None


def _ensure_producto_tienda_compra_column():
    columnas = [row[1] for row in db.session.execute(text("PRAGMA table_info(producto)"))]
    if 'tienda_compra' not in columnas:
        db.session.execute(text("ALTER TABLE producto ADD COLUMN tienda_compra VARCHAR(80)"))
        db.session.commit()

# ========== RUTAS API ==========

@app.route('/', methods=['GET'])
def index():
    return send_from_directory(base_dir, 'movil.html')


@app.route('/movil', methods=['GET'])
@app.route('/movil.html', methods=['GET'])
def movil_page():
    return send_from_directory(base_dir, 'movil.html')

@app.route('/api/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok', 'mensaje': 'Servidor funcionando'})

@app.route('/api/productos', methods=['GET'])
def get_productos():
    productos = Producto.query.all()
    return jsonify([p.to_dict() for p in productos])

@app.route('/api/productos', methods=['POST'])
def add_producto():
    data, error = _get_json_data()
    if error:
        return error

    nombre = (data.get('nombre') or '').strip()
    if not nombre:
        return jsonify({'error': "'nombre' es obligatorio"}), 400

    try:
        cantidad_actual = _safe_float(data.get('cantidad_actual', 0), 'cantidad_actual')
        cantidad_minima = _safe_float(data.get('cantidad_minima', 1), 'cantidad_minima')
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    if cantidad_actual < 0 or cantidad_minima < 0:
        return jsonify({'error': 'Las cantidades no pueden ser negativas'}), 400

    tienda_compra = (data.get('tienda_compra') or '').strip() or None

    nuevo = Producto(
        nombre=nombre,
        categoria=data.get('categoria', 'Otros'),
        unidad=data.get('unidad', 'unidad'),
        cantidad_actual=cantidad_actual,
        cantidad_minima=cantidad_minima,
        ubicacion=data.get('ubicacion', 'Alacena'),
        tienda_compra=tienda_compra
    )
    db.session.add(nuevo)
    db.session.commit()
    return jsonify(nuevo.to_dict()), 201

@app.route('/api/productos/<int:id>', methods=['DELETE'])
def delete_producto(id):
    producto = Producto.query.get_or_404(id)
    ListaCompra.query.filter_by(producto_id=producto.id).delete(synchronize_session=False)
    Movimiento.query.filter_by(producto_id=producto.id).delete(synchronize_session=False)
    db.session.delete(producto)
    db.session.commit()
    return jsonify({'status': 'ok'})

@app.route('/api/movimientos', methods=['POST'])
def registrar_movimiento():
    data, error = _get_json_data()
    if error:
        return error

    tipo = data.get('tipo')
    if tipo not in {'entrada', 'salida'}:
        return jsonify({'error': "'tipo' debe ser 'entrada' o 'salida'"}), 400

    try:
        producto_id = int(data.get('producto_id'))
        cantidad = _safe_float(data.get('cantidad'), 'cantidad')
    except (TypeError, ValueError):
        return jsonify({'error': "'producto_id' o 'cantidad' inválidos"}), 400

    if cantidad <= 0:
        return jsonify({'error': "'cantidad' debe ser mayor que 0"}), 400

    producto = db.session.get(Producto, producto_id)
    
    if not producto:
        return jsonify({'error': 'Producto no encontrado'}), 404
    
    # Actualizar cantidad
    if tipo == 'salida':
        if cantidad > producto.cantidad_actual:
            return jsonify({'error': 'Stock insuficiente para registrar salida'}), 400
        producto.cantidad_actual -= cantidad
    elif tipo == 'entrada':
        producto.cantidad_actual += cantidad
    
    # Registrar movimiento
    movimiento = Movimiento(
        producto_id=producto_id,
        tipo=tipo,
        cantidad=cantidad,
        usuario=data.get('usuario', 'ordenador')
    )
    db.session.add(movimiento)
    
    # Si baja del mínimo, agregar a lista de compras automáticamente
    if producto.cantidad_actual <= producto.cantidad_minima:
        existente = ListaCompra.query.filter_by(
            producto_id=producto.id, comprado=False
        ).first()
        if not existente:
            nueva_compra = ListaCompra(
                producto_id=producto.id,
                cantidad_pendiente=producto.cantidad_minima * 2,
                prioridad=2 if producto.cantidad_actual <= 0 else 1
            )
            db.session.add(nueva_compra)
    
    db.session.commit()
    return jsonify({'status': 'ok', 'nueva_cantidad': producto.cantidad_actual})

@app.route('/api/lista_compras', methods=['GET'])
def get_lista_compras():
    items = ListaCompra.query.filter_by(comprado=False).all()
    resultado = []
    for item in items:
        producto = Producto.query.get(item.producto_id)
        if producto:
            resultado.append({
                'id': item.id,
                'producto_id': item.producto_id,
                'producto_nombre': producto.nombre,
                'cantidad': item.cantidad_pendiente,
                'unidad': producto.unidad,
                'prioridad': item.prioridad
            })
    return jsonify(resultado)

@app.route('/api/lista_compras', methods=['POST'])
def add_to_lista():
    data, error = _get_json_data()
    if error:
        return error

    try:
        producto_id = int(data.get('producto_id'))
        cantidad = _safe_float(data.get('cantidad', 1), 'cantidad')
        prioridad = int(data.get('prioridad', 1))
    except (TypeError, ValueError):
        return jsonify({'error': 'Datos inválidos para lista de compras'}), 400

    if cantidad <= 0:
        return jsonify({'error': "'cantidad' debe ser mayor que 0"}), 400
    if prioridad not in {1, 2}:
        return jsonify({'error': "'prioridad' debe ser 1 o 2"}), 400

    producto = db.session.get(Producto, producto_id)
    if not producto:
        return jsonify({'error': 'Producto no encontrado'}), 404

    existente = ListaCompra.query.filter_by(producto_id=producto_id, comprado=False).first()
    if existente:
        existente.cantidad_pendiente += cantidad
        existente.prioridad = max(existente.prioridad, prioridad)
        db.session.commit()
        return jsonify({'id': existente.id, 'status': 'actualizado'}), 200

    nueva = ListaCompra(
        producto_id=producto_id,
        cantidad_pendiente=cantidad,
        prioridad=prioridad
    )
    db.session.add(nueva)
    db.session.commit()
    return jsonify({'id': nueva.id}), 201

@app.route('/api/lista_compras/<int:id>/comprar', methods=['PUT'])
def marcar_comprado(id):
    item = ListaCompra.query.get_or_404(id)
    producto = db.session.get(Producto, item.producto_id)

    if producto:
        producto.cantidad_actual += item.cantidad_pendiente
        movimiento = Movimiento(
            producto_id=producto.id,
            tipo='entrada',
            cantidad=item.cantidad_pendiente,
            usuario='movil'
        )
        db.session.add(movimiento)

    item.comprado = True
    db.session.commit()
    return jsonify({'status': 'ok', 'nueva_cantidad': producto.cantidad_actual if producto else None})

@app.route('/api/lista_compras/<int:id>', methods=['DELETE'])
def eliminar_de_lista(id):
    item = ListaCompra.query.get_or_404(id)
    db.session.delete(item)
    db.session.commit()
    return jsonify({'status': 'ok'})

# ========== INICIAR SERVIDOR ==========
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        _ensure_producto_tienda_compra_column()
        print("✅ Base de datos creada/verificada")
        print("🚀 Servidor iniciado en http://localhost:5000")
    app.run(host='0.0.0.0', port=5000, debug=True)