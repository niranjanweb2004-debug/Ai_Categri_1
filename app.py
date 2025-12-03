"""
ShopManager SaaS Platform - Multi-tenant Shop Management System
Complete All-in-One Solution for Kirana, Medical, Clothing, Mechanical Shops

Run:
  pip install flask flask-login flask-sqlalchemy pandas reportlab
  python app.py

Access: http://localhost:5000
Super Admin: admin@shopmanager.com / admin123
"""

import os, uuid, json, re, base64
from datetime import datetime, timedelta
from functools import wraps
from io import BytesIO

from flask import (Flask, render_template, request, redirect, url_for,
                   flash, send_file, jsonify)
from flask_sqlalchemy import SQLAlchemy
from flask_login import (LoginManager, login_user, logout_user, login_required,
                         current_user, UserMixin)
from werkzeug.security import generate_password_hash, check_password_hash
import pandas as pd
from reportlab.lib.pagesizes import A6, landscape
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm

# ---------- CONFIG ----------
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, 'templates')
STATIC_DIR = os.path.join(BASE_DIR, 'static')
DB_PATH = os.path.join(BASE_DIR, 'shopmanager.db')
SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-secret-change-me-prod')

os.makedirs(TEMPLATES_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)
os.makedirs(os.path.join(STATIC_DIR, 'css'), exist_ok=True)
os.makedirs(os.path.join(STATIC_DIR, 'js'), exist_ok=True)

app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=STATIC_DIR)
app.config['SECRET_KEY'] = SECRET_KEY
app.config['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{DB_PATH}"
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)
login = LoginManager(app)
login.login_view = 'login'

# ---------- MODELS ----------
def gen_id(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"

class RoleEnum:
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    CASHIER = "cashier"

class SubscriptionStatus:
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"

class Tenant(db.Model):
    """Each shop is a separate tenant"""
    __tablename__ = 'tenants'
    
    tenant_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("T"))
    shop_name = db.Column(db.String(255), nullable=False)
    owner_name = db.Column(db.String(255), nullable=False)
    shop_category = db.Column(db.String(100), nullable=False)
    shop_address = db.Column(db.Text)
    city = db.Column(db.String(100))
    pincode = db.Column(db.String(10))
    mobile = db.Column(db.String(15), unique=True, nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False)
    gst_number = db.Column(db.String(20))
    
    subscription_plan = db.Column(db.String(50), default='free-trial')
    subscription_status = db.Column(db.String(20), default='active')
    subscription_start = db.Column(db.DateTime, default=datetime.utcnow)
    subscription_end = db.Column(db.DateTime)
    
    total_sales_count = db.Column(db.Integer, default=0)
    total_revenue = db.Column(db.Float, default=0.0)
    total_customers = db.Column(db.Integer, default=0)
    total_products = db.Column(db.Integer, default=0)
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    users = db.relationship('User', backref='tenant', lazy=True)

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    user_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("U"))
    tenant_id = db.Column(db.String, db.ForeignKey('tenants.tenant_id'), nullable=True)
    name = db.Column(db.String(100))
    email = db.Column(db.String(200), unique=True, index=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), default=RoleEnum.CASHIER)
    profile_picture = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def get_id(self): return self.user_id
    def set_password(self, password): self.password_hash = generate_password_hash(password)
    def check_password(self, password): return check_password_hash(self.password_hash, password)
    
    @property
    def subscription(self):
        if self.role == RoleEnum.SUPER_ADMIN:
            return None
        return Subscription.query.filter_by(tenant_id=self.tenant_id).first()

class Subscription(db.Model):
    __tablename__ = 'subscriptions'
    subscription_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("SUB"))
    tenant_id = db.Column(db.String, db.ForeignKey('tenants.tenant_id'), nullable=False)
    plan = db.Column(db.String(50), nullable=False)
    start_date = db.Column(db.DateTime, default=datetime.utcnow)
    end_date = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), default=SubscriptionStatus.ACTIVE)
    
    def is_active(self):
        if self.status == SubscriptionStatus.ACTIVE and self.end_date >= datetime.utcnow():
            return True
        return False
    
    def days_left(self):
        delta = self.end_date - datetime.utcnow()
        return max(delta.days, 0)

class Customer(db.Model):
    __tablename__ = 'customers'
    customer_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("C"))
    tenant_id = db.Column(db.String, db.ForeignKey('tenants.tenant_id'), nullable=False)
    name = db.Column(db.String(200), nullable=False, index=True)
    phone = db.Column(db.String(50), nullable=True, index=True)
    address = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def balance(self):
        total_sales = db.session.query(db.func.coalesce(db.func.sum(Sale.total_price),0.0)).filter(
            Sale.customer_id==self.customer_id, Sale.tenant_id==self.tenant_id
        ).scalar() or 0.0
        total_paid = db.session.query(db.func.coalesce(db.func.sum(Payment.amount),0.0)).filter(
            Payment.customer_id==self.customer_id, Payment.tenant_id==self.tenant_id
        ).scalar() or 0.0
        return round(total_sales - total_paid, 2)
    
    def get_payment_summary(self):
        total_sales = db.session.query(db.func.coalesce(db.func.sum(Sale.total_price),0.0)).filter(
            Sale.customer_id==self.customer_id, Sale.tenant_id==self.tenant_id
        ).scalar() or 0.0
        total_paid = db.session.query(db.func.coalesce(db.func.sum(Payment.amount),0.0)).filter(
            Payment.customer_id==self.customer_id, Payment.tenant_id==self.tenant_id
        ).scalar() or 0.0
        balance = total_sales - total_paid
        
        return {
            'total_sales': total_sales,
            'total_paid': total_paid,
            'balance': balance,
            'due_sales': Sale.query.filter(
                Sale.customer_id==self.customer_id,
                Sale.tenant_id==self.tenant_id
            ).filter(Sale.total_price > Sale.amount_paid()).count(),
            'last_payment': Payment.query.filter(
                Payment.customer_id==self.customer_id,
                Payment.tenant_id==self.tenant_id
            ).order_by(Payment.created_at.desc()).first()
        }

class Product(db.Model):
    __tablename__ = 'products'
    product_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("P"))
    tenant_id = db.Column(db.String, db.ForeignKey('tenants.tenant_id'), nullable=False)
    name = db.Column(db.String(200), nullable=False, index=True)
    price = db.Column(db.Float, nullable=False)
    purchase_price = db.Column(db.Float, nullable=True)
    quantity_in_stock = db.Column(db.Integer, default=0, index=True)
    category = db.Column(db.String(100))
    
    # Category-specific fields
    expiry_date = db.Column(db.Date, nullable=True)
    size = db.Column(db.String(50), nullable=True)
    color = db.Column(db.String(50), nullable=True)
    brand = db.Column(db.String(100), nullable=True)
    weight = db.Column(db.String(50), nullable=True)
    model = db.Column(db.String(100), nullable=True)
    warranty = db.Column(db.Integer, nullable=True)
    specifications = db.Column(db.Text, nullable=True)
    batch_number = db.Column(db.String(100), nullable=True)
    hsn_code = db.Column(db.String(50), nullable=True)
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class Sale(db.Model):
    __tablename__ = 'sales'
    sale_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("S"))
    tenant_id = db.Column(db.String, db.ForeignKey('tenants.tenant_id'), nullable=False)
    sale_datetime = db.Column(db.DateTime, default=datetime.utcnow)
    total_price = db.Column(db.Float, nullable=False)
    total_cost = db.Column(db.Float, nullable=True)
    cashier_id = db.Column(db.String, db.ForeignKey('users.user_id'), nullable=True)
    customer_id = db.Column(db.String, db.ForeignKey('customers.customer_id'), nullable=True)
    comments = db.Column(db.String, nullable=True)
    
    customer = db.relationship('Customer', backref='sales')
    items = db.relationship('SaleItem', backref='sale', cascade='all, delete-orphan')
    payments = db.relationship('Payment', backref='sale', lazy=True)

    def amount_paid(self):
        total = db.session.query(db.func.coalesce(db.func.sum(Payment.amount),0.0)).filter(
            Payment.sale_id==self.sale_id, Payment.tenant_id==self.tenant_id
        ).scalar() or 0.0
        return round(total, 2)
    
    def due_amount(self):
        return round(self.total_price - self.amount_paid(), 2)

class SaleItem(db.Model):
    __tablename__ = 'sale_items'
    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.String, db.ForeignKey('sales.sale_id'))
    product_id = db.Column(db.String, db.ForeignKey('products.product_id'))
    tenant_id = db.Column(db.String, db.ForeignKey('tenants.tenant_id'), nullable=False)
    product_name = db.Column(db.String(200))
    quantity_sold = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Float, nullable=False)
    unit_cost = db.Column(db.Float, nullable=True)
    line_total = db.Column(db.Float, nullable=False)

class Payment(db.Model):
    __tablename__ = 'payments'
    payment_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("PAY"))
    tenant_id = db.Column(db.String, db.ForeignKey('tenants.tenant_id'), nullable=False)
    customer_id = db.Column(db.String, db.ForeignKey('customers.customer_id'), nullable=True)
    sale_id = db.Column(db.String, db.ForeignKey('sales.sale_id'), nullable=True)
    amount = db.Column(db.Float, nullable=False)
    method = db.Column(db.String(50), nullable=True)
    note = db.Column(db.String, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# ---------- INIT DB ----------
with app.app_context():
    db.create_all()

# ---------- AUTH & PERMISSIONS ----------
@login.user_loader
def load_user(user_id):
    return User.query.get(user_id)

def tenant_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if current_user.role == RoleEnum.SUPER_ADMIN:
            return f(*args, **kwargs)
        if not current_user.tenant_id:
            flash("Tenant access required", "danger")
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

def subscription_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if current_user.role == RoleEnum.SUPER_ADMIN:
            return f(*args, **kwargs)
        sub = Subscription.query.filter_by(tenant_id=current_user.tenant_id).first()
        if not sub or not sub.is_active():
            flash("This feature requires an active subscription", "warning")
            return redirect(url_for('subscription'))
        return f(*args, **kwargs)
    return decorated_function

def super_admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if current_user.role != RoleEnum.SUPER_ADMIN:
            flash("Access denied - Super Admin only", "danger")
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

# ---------- TEMPLATE FILES ----------
def ensure_files():
    templates = {
        'base.html': BASE_HTML,
        'dashboard.html': DASHBOARD_HTML,
        'products.html': PRODUCTS_HTML,
        'product_form.html': PRODUCT_FORM_HTML,
        'product_lookup.html': PRODUCT_LOOKUP_HTML,
        'sales.html': SALES_HTML,
        'sale_form.html': SALE_FORM_HTML,
        'invoice.html': INVOICE_HTML,
        'login.html': LOGIN_HTML,
        'register.html': REGISTER_HTML,
        'subscription.html': SUBSCRIPTION_HTML,
        'profile.html': PROFILE_HTML,
        'customers.html': CUSTOMERS_HTML,
        'customer_view.html': CUSTOMER_VIEW_HTML,
        'search_customers.html': SEARCH_CUSTOMERS_HTML,
        'customers_due.html': CUSTOMERS_DUE_HTML,
        'customers_advance.html': CUSTOMERS_ADVANCE_HTML,
        'admin_dashboard.html': ADMIN_DASHBOARD_HTML,
        'admin_shops_list.html': ADMIN_SHOPS_LIST_HTML,
    }
    
    for name, content in templates.items():
        path = os.path.join(TEMPLATES_DIR, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
    
    # Static files
    css_path = os.path.join(STATIC_DIR, 'css', 'custom.css')
    with open(css_path, 'w', encoding='utf-8') as f:
        f.write(CSS_CONTENT)
    
    js_path = os.path.join(STATIC_DIR, 'js', 'sale_cart.js')
    with open(js_path, 'w', encoding='utf-8') as f:
        f.write(SALE_CART_JS)

# ---------- TEMPLATE CONTENT ----------
BASE_HTML = '''<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>ShopManager - {% block title %}{% endblock %}</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <link rel="stylesheet" href="{{ url_for('static', filename='css/custom.css') }}">
</head>
<body>
    <nav class="navbar navbar-expand-lg navbar-dark bg-primary">
        <div class="container-fluid">
            <a class="navbar-brand fw-bold" href="{{ url_for('dashboard') }}">
                <span class="d-none d-sm-inline">🏪 ShopManager</span>
                <span class="d-inline d-sm-none">🏪 SM</span>
            </a>
            
            <div class="d-none d-lg-flex ms-auto">
                {% if current_user.is_authenticated %}
                <span class="navbar-text me-3 text-white">
                    <small>Hi, {{ current_user.name }}</small>
                    {% if current_user.tenant %}
                    <br><small class="opacity-75">{{ current_user.tenant.shop_name }}</small>
                    {% endif %}
                </span>
                {% if current_user.role != 'super_admin' %}
                <a class="btn btn-outline-light btn-sm me-2" href="{{ url_for('subscription') }}">
                    <small>📅 Subscription</small>
                </a>
                {% endif %}
                <a class="btn btn-outline-light btn-sm me-2" href="{{ url_for('profile') }}">
                    <small>👤 Profile</small>
                </a>
                <a class="btn btn-light btn-sm" href="{{ url_for('logout') }}">
                    <small>🚪 Logout</small>
                </a>
                {% else %}
                <a class="btn btn-light btn-sm" href="{{ url_for('login') }}">🔐 Login</a>
                {% endif %}
            </div>

            <button class="navbar-toggler d-lg-none" type="button" data-bs-toggle="offcanvas" data-bs-target="#mobileSidebar">
                <span class="navbar-toggler-icon"></span>
            </button>
        </div>
    </nav>

    <div class="container-fluid">
        <div class="row">
            <!-- Mobile Sidebar -->
            <div class="offcanvas offcanvas-start d-lg-none" tabindex="-1" id="mobileSidebar">
                <div class="offcanvas-header bg-primary text-white">
                    <div class="d-flex align-items-center w-100">
                        {% if current_user.is_authenticated %}
                        <div class="me-3">
                            {% if current_user.profile_picture %}
                            <img src="{{ current_user.profile_picture }}" class="rounded-circle" style="width: 50px; height: 50px; object-fit: cover;">
                            {% else %}
                            <div class="bg-light rounded-circle d-flex align-items-center justify-content-center" style="width: 50px; height: 50px;">
                                <span class="text-primary fw-bold fs-6">{{ current_user.name[0]|upper }}</span>
                            </div>
                            {% endif %}
                        </div>
                        <div class="flex-grow-1">
                            <h6 class="offcanvas-title mb-1">{{ current_user.name }}</h6>
                            {% if current_user.tenant %}
                            <small class="opacity-75 d-block">{{ current_user.tenant.shop_name }}</small>
                            {% endif %}
                            <div class="mt-1">
                                {% if current_user.role == 'super_admin' %}
                                <span class="badge bg-danger">👑 Super Admin</span>
                                {% elif current_user.subscription and current_user.subscription.is_active() %}
                                <span class="badge bg-success">✅ Active</span>
                                <small class="d-block">📅 {{ current_user.subscription.end_date.strftime('%d/%m/%Y') }}</small>
                                {% else %}
                                <span class="badge bg-warning">❌ Inactive</span>
                                {% endif %}
                            </div>
                        </div>
                        {% endif %}
                    </div>
                    <button type="button" class="btn-close btn-close-white" data-bs-dismiss="offcanvas"></button>
                </div>
                
                <div class="offcanvas-body p-0">
                    <div class="p-3 border-bottom bg-light">
                        <div class="row g-2">
                            {% if current_user.role != 'super_admin' %}
                            <div class="col-6">
                                <a class="btn btn-outline-primary w-100 btn-sm" href="{{ url_for('subscription') }}">
                                    📅 Subscription
                                </a>
                            </div>
                            {% endif %}
                            <div class="col-6">
                                <a class="btn btn-outline-primary w-100 btn-sm" href="{{ url_for('profile') }}">
                                    👤 Profile
                                </a>
                            </div>
                            <div class="col-12 mt-2">
                                <a class="btn btn-danger w-100 btn-sm" href="{{ url_for('logout') }}">
                                    🚪 Logout
                                </a>
                            </div>
                        </div>
                    </div>

                    <nav class="nav flex-column">
                        {% if current_user.role == 'super_admin' %}
                        <a class="nav-link sidebar-link {% if request.endpoint == 'admin_dashboard' %}active{% endif %}" href="{{ url_for('admin_dashboard') }}">👑 Admin Dashboard</a>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'admin_shops_list' %}active{% endif %}" href="{{ url_for('admin_shops_list') }}">🏪 All Shops</a>
                        {% else %}
                        <a class="nav-link sidebar-link {% if request.endpoint == 'dashboard' %}active{% endif %}" href="{{ url_for('dashboard') }}">📊 Dashboard</a>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'products' %}active{% endif %}" href="{{ url_for('products') }}">📦 Products</a>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'product_lookup' %}active{% endif %}" href="{{ url_for('product_lookup') }}">🔍 Product Lookup</a>
                        <div class="dropdown-divider mx-3"></div>
                        <a class="nav-link sidebar-link {% if request.endpoint in ['sales', 'new_sale'] %}active{% endif %}" href="{{ url_for('sales') }}">💰 Sales / Billing</a>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'new_sale' %}active{% endif %}" href="{{ url_for('new_sale') }}">🛒 New Sale</a>
                        <div class="dropdown-divider mx-3"></div>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'customers' %}active{% endif %}" href="{{ url_for('customers') }}">👥 Customer History</a>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'search_customers' %}active{% endif %}" href="{{ url_for('search_customers') }}">🔎 Search Customer</a>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'customers_due' %}active{% endif %}" href="{{ url_for('customers_due') }}">⏰ Customers with Due</a>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'customers_advance' %}active{% endif %}" href="{{ url_for('customers_advance') }}">💳 Customers with Advance</a>
                        <div class="dropdown-divider mx-3"></div>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'export_products' %}active{% endif %}" href="{{ url_for('export_products') }}">📤 Export Products</a>
                        <a class="nav-link sidebar-link {% if request.endpoint == 'export_sales' %}active{% endif %}" href="{{ url_for('export_sales') }}">📥 Export Sales</a>
                        {% endif %}
                    </nav>
                </div>
            </div>

            <!-- Desktop Sidebar -->
            <nav class="col-lg-2 bg-light sidebar py-3 d-none d-lg-block">
                <div class="text-center mb-4">
                    {% if current_user.is_authenticated %}
                    {% if current_user.profile_picture %}
                    <img src="{{ current_user.profile_picture }}" class="rounded-circle mb-2" style="width: 60px; height: 60px; object-fit: cover;">
                    {% else %}
                    <div class="bg-primary rounded-circle d-inline-flex align-items-center justify-content-center mb-2" style="width: 60px; height: 60px;">
                        <span class="text-white fw-bold fs-5">{{ current_user.name[0]|upper }}</span>
                    </div>
                    {% endif %}
                    <h6 class="mb-1">{{ current_user.name }}</h6>
                    {% if current_user.tenant %}
                    <small class="text-muted">{{ current_user.tenant.shop_name }}</small>
                    {% endif %}
                    <div class="mt-2">
                        {% if current_user.role == 'super_admin' %}
                        <span class="badge bg-danger">👑 Super Admin</span>
                        {% elif current_user.subscription and current_user.subscription.is_active() %}
                        <span class="badge bg-success">✅ Active</span>
                        <small class="text-muted d-block">📅 {{ current_user.subscription.end_date.strftime('%d/%m/%Y') }}</small>
                        {% else %}
                        <span class="badge bg-warning">❌ Inactive</span>
                        {% endif %}
                    </div>
                    {% endif %}
                </div>

                <ul class="nav flex-column">
                    {% if current_user.role == 'super_admin' %}
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'admin_dashboard' %}active{% endif %}" href="{{ url_for('admin_dashboard') }}">👑 Admin Dashboard</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'admin_shops_list' %}active{% endif %}" href="{{ url_for('admin_shops_list') }}">🏪 All Shops</a></li>
                    {% else %}
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'dashboard' %}active{% endif %}" href="{{ url_for('dashboard') }}">📊 Dashboard</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'products' %}active{% endif %}" href="{{ url_for('products') }}">📦 Products</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'product_lookup' %}active{% endif %}" href="{{ url_for('product_lookup') }}">🔍 Product Lookup</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint in ['sales', 'new_sale'] %}active{% endif %}" href="{{ url_for('sales') }}">💰 Sales / Billing</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'new_sale' %}active{% endif %}" href="{{ url_for('new_sale') }}">🛒 New Sale</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'customers' %}active{% endif %}" href="{{ url_for('customers') }}">👥 Customer History</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'search_customers' %}active{% endif %}" href="{{ url_for('search_customers') }}">🔎 Search Customer</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'customers_due' %}active{% endif %}" href="{{ url_for('customers_due') }}">⏰ Customers with Due</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'customers_advance' %}active{% endif %}" href="{{ url_for('customers_advance') }}">💳 Customers with Advance</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'export_products' %}active{% endif %}" href="{{ url_for('export_products') }}">📤 Export Products</a></li>
                    <li class="nav-item"><a class="nav-link sidebar-link {% if request.endpoint == 'export_sales' %}active{% endif %}" href="{{ url_for('export_sales') }}">📥 Export Sales</a></li>
                    {% endif %}
                </ul>
            </nav>

            <!-- Main Content -->
            <main class="col-12 col-lg-10 py-3 py-lg-4">
                {% block page_header %}
                <div class="page-header mb-4">
                    <div class="d-flex justify-content-between align-items-center">
                        <div>
                            <h2 class="h4 mb-1">{% block page_title %}{% endblock %}</h2>
                            <nav aria-label="breadcrumb">
                                <ol class="breadcrumb mb-0 small">
                                    <li class="breadcrumb-item"><a href="{{ url_for('dashboard') }}" class="text-decoration-none">Dashboard</a></li>
                                    <li class="breadcrumb-item active">{% block breadcrumb %}{% endblock %}</li>
                                </ol>
                            </nav>
                        </div>
                        {% block page_actions %}{% endblock %}
                    </div>
                </div>
                {% endblock %}

                {% with messages = get_flashed_messages(with_categories=true) %}
                    {% if messages %}
                        {% for cat, msg in messages %}
                            <div class="alert alert-{{ cat }} alert-dismissible fade show" role="alert">
                                {{ msg }}
                                <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
                            </div>
                        {% endfor %}
                    {% endif %}
                {% endwith %}
                
                {% block content %}{% endblock %}
            </main>
        </div>
    </div>

    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js"></script>
    {% block scripts %}{% endblock %}
</body>
</html>'''

DASHBOARD_HTML = '''{% extends "base.html" %}
{% block title %}Dashboard{% endblock %}
{% block page_title %}Dashboard{% endblock %}
{% block breadcrumb %}Dashboard{% endblock %}
{% block content %}
<div class="row g-2 mb-4">
    <div class="col-6 col-md-3">
        <div class="card dashboard-card h-100">
            <div class="card-body p-3">
                <h6 class="card-title text-muted small">Revenue (Total)</h6>
                <h4 class="text-primary mb-1">₹ {{ '%.2f'|format(total_revenue or 0.0) }}</h4>
                <small class="text-muted">Profit: ₹ {{ '%.2f'|format(total_profit or 0.0) }}</small>
            </div>
        </div>
    </div>
    <div class="col-6 col-md-3">
        <div class="card dashboard-card h-100">
            <div class="card-body p-3">
                <h6 class="card-title text-muted small">Items Sold</h6>
                <h4 class="text-success mb-1">{{ total_items_sold or 0 }}</h4>
                <small class="text-muted">Total bills: {{ total_bills or 0 }}</small>
            </div>
        </div>
    </div>
    <div class="col-6 col-md-3">
        <div class="card dashboard-card h-100">
            <div class="card-body p-3">
                <h6 class="card-title text-muted small">Total Products</h6>
                <h4 class="text-info mb-1">{{ total_products or 0 }}</h4>
                <small class="text-muted">Active items</small>
            </div>
        </div>
    </div>
    <div class="col-6 col-md-3">
        <div class="card dashboard-card h-100">
            <div class="card-body p-3">
                <h6 class="card-title text-muted small">Total Customers</h6>
                <h4 class="text-warning mb-1">{{ total_customers or 0 }}</h4>
                <small class="text-muted">Registered</small>
            </div>
        </div>
    </div>
</div>

{% if category_alerts %}
<div class="row mb-4">
    <div class="col-12">
        <div class="card border-warning">
            <div class="card-body">
                <h6 class="card-title text-warning">⚠️ Category Alerts</h6>
                {% for alert in category_alerts %}
                <div class="alert alert-{{ alert.type }} alert-dismissible fade show mb-2" role="alert">
                    {{ alert.message }}
                    <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
                </div>
                {% endfor %}
            </div>
        </div>
    </div>
</div>
{% endif %}

<div class="row g-2 mb-4">
    <div class="col-12 col-md-6">
        <div class="card dashboard-card h-100">
            <div class="card-body p-3">
                <h6 class="card-title text-muted small">Low Stock Alert</h6>
                {% if low_stock %}
                    <div class="table-responsive">
                        <table class="table table-sm table-borderless mb-0">
                            <tbody>
                                {% for p in low_stock %}
                                <tr>
                                    <td class="small">{{ p.name }}</td>
                                    <td class="text-end"><span class="badge bg-warning">{{ p.quantity_in_stock }}</span></td>
                                </tr>
                                {% endfor %}
                            </tbody>
                        </table>
                    </div>
                {% else %}
                    <p class="text-success mb-0 small">✅ No low stock items</p>
                {% endif %}
            </div>
        </div>
    </div>
    <div class="col-12 col-md-6">
        <div class="card dashboard-card h-100">
            <div class="card-body p-3">
                <h6 class="card-title text-muted small">Recent Sales</h6>
                {% if recent_sales %}
                    <div class="table-responsive">
                        <table class="table table-sm table-borderless mb-0">
                            <tbody>
                                {% for s in recent_sales %}
                                <tr>
                                    <td class="small">{{ s.sale_id[:8] }}...</td>
                                    <td class="small">{{ s.customer.name if s.customer else 'Walk-in' }}</td>
                                    <td class="text-end small">₹ {{ '%.2f'|format(s.total_price) }}</td>
                                </tr>
                                {% endfor %}
                            </tbody>
                        </table>
                    </div>
                {% else %}
                    <p class="text-muted mb-0 small">No recent sales</p>
                {% endif %}
            </div>
        </div>
    </div>
</div>

<div class="row g-3">
    <div class="col-12 col-lg-6">
        <div class="card">
            <div class="card-body">
                <h6 class="card-title">Sales Trend (Last 30 Days)</h6>
                <div class="chart-container">
                    <canvas id="revenueChart"></canvas>
                </div>
            </div>
        </div>
    </div>
    <div class="col-12 col-lg-6">
        <div class="card">
            <div class="card-body">
                <h6 class="card-title">Best Selling Products</h6>
                <div class="chart-container">
                    <canvas id="bestChart"></canvas>
                </div>
            </div>
        </div>
    </div>
</div>

<script>
async function loadRevenue(){
    try {
        const res = await fetch('/api/revenue_30_days');
        const data = await res.json();
        const ctx = document.getElementById('revenueChart');
        if(ctx){
            if(window._revChart) window._revChart.destroy();
            window._revChart = new Chart(ctx, {
                type: 'line',
                data: { 
                    labels: data.labels, 
                    datasets: [{ 
                        label: 'Revenue', 
                        data: data.values, 
                        fill: false, 
                        tension: 0.3,
                        borderColor: 'rgba(54, 162, 235, 1)',
                        backgroundColor: 'rgba(54, 162, 235, 0.1)'
                    }] 
                },
                options: { 
                    responsive: true, 
                    maintainAspectRatio: false,
                    scales:{ 
                        y:{ beginAtZero:true }
                    } 
                }
            });
        }
    } catch (error) {
        console.error('Error loading revenue data:', error);
    }
}

async function loadBest(){
    try {
        const res = await fetch('/api/best_sellers');
        const data = await res.json();
        const ctx = document.getElementById('bestChart');
        if(ctx){
            if(window._bestChart) window._bestChart.destroy();
            window._bestChart = new Chart(ctx, {
                type: 'bar',
                data: { 
                    labels: data.labels, 
                    datasets: [{ 
                        label: "Units Sold", 
                        data: data.values,
                        backgroundColor: 'rgba(75, 192, 192, 0.5)',
                        borderColor: 'rgba(75, 192, 192, 1)',
                        borderWidth: 1
                    }] 
                },
                options: { 
                    responsive: true,
                    maintainAspectRatio: false,
                    scales:{ 
                        y:{ beginAtZero:true }
                    } 
                }
            });
        }
    } catch (error) {
        console.error('Error loading best sellers data:', error);
    }
}

document.addEventListener('DOMContentLoaded', ()=>{ 
    loadRevenue(); 
    loadBest(); 
});
</script>
{% endblock %}'''

PROFILE_HTML = '''{% extends "base.html" %}
{% block title %}Profile Management{% endblock %}
{% block page_title %}Profile Management{% endblock %}
{% block breadcrumb %}Profile{% endblock %}
{% block content %}
<div class="row">
    <div class="col-12 col-lg-8">
        <div class="card">
            <div class="card-body">
                <h5 class="card-title">Profile Information</h5>
                <form method="post" action="{{ url_for('update_profile') }}">
                    <div class="row mb-3">
                        <div class="col-md-6">
                            <label class="form-label">Full Name</label>
                            <input type="text" class="form-control" name="name" value="{{ current_user.name }}" required>
                        </div>
                        <div class="col-md-6">
                            <label class="form-label">Email Address</label>
                            <input type="email" class="form-control" value="{{ current_user.email }}" disabled>
                            <small class="text-muted">Email cannot be changed</small>
                        </div>
                    </div>
                    
                    <div class="row mb-3">
                        <div class="col-md-6">
                            <label class="form-label">Current Password</label>
                            <input type="password" class="form-control" name="current_password" placeholder="Enter current password to make changes">
                        </div>
                        <div class="col-md-6">
                            <label class="form-label">New Password</label>
                            <input type="password" class="form-control" name="new_password" placeholder="Leave blank to keep current">
                        </div>
                    </div>
                    
                    <button type="submit" class="btn btn-primary">Update Profile</button>
                </form>
            </div>
        </div>
    </div>
    
    <div class="col-12 col-lg-4">
        <div class="card">
            <div class="card-body text-center">
                <h5 class="card-title">Profile Picture</h5>
                {% if current_user.profile_picture %}
                <img src="{{ current_user.profile_picture }}" class="rounded-circle mb-3" style="width: 150px; height: 150px; object-fit: cover;">
                {% else %}
                <div class="bg-primary rounded-circle d-inline-flex align-items-center justify-content-center mb-3" style="width: 150px; height: 150px;">
                    <span class="text-white fw-bold fs-1">{{ current_user.name[0]|upper }}</span>
                </div>
                {% endif %}
                
                <form method="post" action="{{ url_for('upload_profile_picture') }}" enctype="multipart/form-data">
                    <div class="mb-3">
                        <input class="form-control" type="file" name="profile_picture" accept="image/*" required>
                    </div>
                    <button type="submit" class="btn btn-success w-100">Upload New Picture</button>
                </form>
                
                {% if current_user.profile_picture %}
                <form method="post" action="{{ url_for('remove_profile_picture') }}" class="mt-2">
                    <button type="submit" class="btn btn-outline-danger w-100" onclick="return confirm('Remove profile picture?')">Remove Picture</button>
                </form>
                {% endif %}
            </div>
        </div>
        
        <div class="card mt-3">
            <div class="card-body">
                <h5 class="card-title">Subscription Status</h5>
                {% if current_user.role == 'super_admin' %}
                <div class="alert alert-info">
                    <strong>Super Admin Account</strong><br>
                    Full access to all features
                </div>
                {% elif current_user.subscription and current_user.subscription.is_active() %}
                <div class="alert alert-success">
                    <strong>Active</strong><br>
                    Plan: {{ current_user.subscription.plan }}<br>
                    Expires: {{ current_user.subscription.end_date.strftime('%d/%m/%Y') }}<br>
                    Days Left: {{ current_user.subscription.days_left() }}
                </div>
                <a href="{{ url_for('subscription') }}" class="btn btn-outline-primary w-100">Manage Subscription</a>
                {% else %}
                <div class="alert alert-warning">
                    <strong>No Active Subscription</strong>
                </div>
                <a href="{{ url_for('subscription') }}" class="btn btn-primary w-100">Get Subscription</a>
                {% endif %}
            </div>
        </div>
    </div>
</div>
{% endblock %}'''

CUSTOMERS_HTML = '''{% extends "base.html" %}
{% block title %}Customer Management{% endblock %}
{% block page_title %}Customer Management{% endblock %}
{% block breadcrumb %}Customer History{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <h5 class="card-title">All Customers</h5>
        <div class="table-responsive">
            <table class="table table-striped table-hover">
                <thead class="table-light">
                    <tr>
                        <th>Name</th>
                        <th>Phone</th>
                        <th>Balance</th>
                        <th>Joined</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    {% for c in customers %}
                    <tr>
                        <td>{{ c.name }}</td>
                        <td>{{ c.phone or '-' }}</td>
                        <td>
                            {% set bal=c.balance() %}
                            {% if bal>0 %}
                            <span class="badge bg-danger">₹ {{ '%.2f'|format(bal) }} Due</span>
                            {% elif bal<0 %}
                            <span class="badge bg-success">₹ {{ '%.2f'|format(-bal) }} Advance</span>
                            {% else %}
                            <span class="badge bg-secondary">₹ 0.00</span>
                            {% endif %}
                        </td>
                        <td>{{ c.created_at.strftime('%Y-%m-%d') }}</td>
                        <td>
                            <a class="btn btn-outline-primary btn-sm" href="{{ url_for('view_customer', customer_id=c.customer_id) }}">View</a>
                        </td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>
</div>
{% endblock %}'''

CUSTOMERS_DUE_HTML = '''{% extends "base.html" %}
{% block title %}Customers with Due{% endblock %}
{% block page_title %}Customers with Due{% endblock %}
{% block breadcrumb %}Customers with Due{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <h5 class="card-title">Customers with Outstanding Dues</h5>
        <div class="table-responsive">
            <table class="table table-striped table-hover">
                <thead class="table-light">
                    <tr>
                        <th>Name</th>
                        <th>Phone</th>
                        <th>Due Amount</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    {% for c in customers %}
                    {% set bal=c.balance() %}
                    {% if bal>0 %}
                    <tr>
                        <td>{{ c.name }}</td>
                        <td>{{ c.phone or '-' }}</td>
                        <td class="text-danger fw-bold">₹ {{ '%.2f'|format(bal) }}</td>
                        <td>
                            <a class="btn btn-outline-primary btn-sm" href="{{ url_for('view_customer', customer_id=c.customer_id) }}">View Details</a>
                        </td>
                    </tr>
                    {% endif %}
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>
</div>
{% endblock %}'''

CUSTOMERS_ADVANCE_HTML = '''{% extends "base.html" %}
{% block title %}Customers with Advance{% endblock %}
{% block page_title %}Customers with Advance{% endblock %}
{% block breadcrumb %}Customers with Advance{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <h5 class="card-title">Customers with Advance Payments</h5>
        <div class="table-responsive">
            <table class="table table-striped table-hover">
                <thead class="table-light">
                    <tr>
                        <th>Name</th>
                        <th>Phone</th>
                        <th>Advance Amount</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    {% for c in customers %}
                    {% set bal=c.balance() %}
                    {% if bal<0 %}
                    <tr>
                        <td>{{ c.name }}</td>
                        <td>{{ c.phone or '-' }}</td>
                        <td class="text-success fw-bold">₹ {{ '%.2f'|format(-bal) }}</td>
                        <td>
                            <a class="btn btn-outline-primary btn-sm" href="{{ url_for('view_customer', customer_id=c.customer_id) }}">View Details</a>
                        </td>
                    </tr>
                    {% endif %}
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>
</div>
{% endblock %}'''

PRODUCTS_HTML = '''{% extends "base.html" %}
{% block title %}Products Management{% endblock %}
{% block page_title %}Products Management{% endblock %}
{% block breadcrumb %}Products{% endblock %}
{% block page_actions %}
<a href="{{ url_for('add_product') }}" class="btn btn-primary btn-sm">+ Add Product</a>
{% endblock %}
{% block content %}
<div class="table-responsive">
    <table class="table table-striped table-hover">
        <thead class="table-light">
            <tr>
                <th>SKU</th>
                <th>Name</th>
                <th>Price</th>
                <th>Stock</th>
                <th>Category</th>
                {% if current_user.tenant and current_user.tenant.shop_category == 'medical' %}
                <th>Expiry Date</th>
                <th>Batch No.</th>
                {% elif current_user.tenant and current_user.tenant.shop_category == 'clothing' %}
                <th>Size</th>
                <th>Color</th>
                {% elif current_user.tenant and current_user.tenant.shop_category == 'electronics' %}
                <th>Brand</th>
                <th>Warranty</th>
                {% endif %}
                <th>Actions</th>
            </tr>
        </thead>
        <tbody>
            {% for p in products %}
            <tr>
                <td><code>{{ p.product_id }}</code></td>
                <td>{{ p.name }}</td>
                <td>₹ {{ '%.2f'|format(p.price) }}</td>
                <td>
                    {% if p.quantity_in_stock <= 10 %}
                    <span class="badge bg-warning">{{ p.quantity_in_stock }}</span>
                    {% else %}
                    <span class="badge bg-success">{{ p.quantity_in_stock }}</span>
                    {% endif %}
                </td>
                <td>{{ p.category or '-' }}</td>
                
                {% if current_user.tenant and current_user.tenant.shop_category == 'medical' %}
                <td>
                    {% if p.expiry_date %}
                        {% if p.expiry_date < current_date %}
                        <span class="badge bg-danger">{{ p.expiry_date.strftime('%d/%m/%Y') }}</span>
                        {% elif p.expiry_date <= expiry_warning_date %}
                        <span class="badge bg-warning">{{ p.expiry_date.strftime('%d/%m/%Y') }}</span>
                        {% else %}
                        <span class="badge bg-success">{{ p.expiry_date.strftime('%d/%m/%Y') }}</span>
                        {% endif %}
                    {% else %}-{% endif %}
                </td>
                <td>{{ p.batch_number or '-' }}</td>
                
                {% elif current_user.tenant and current_user.tenant.shop_category == 'clothing' %}
                <td>{{ p.size or '-' }}</td>
                <td>
                    {% if p.color %}
                    <span class="badge" style="background-color: {{ p.color.lower() }}; color: white;">{{ p.color }}</span>
                    {% else %}-{% endif %}
                </td>
                
                {% elif current_user.tenant and current_user.tenant.shop_category == 'electronics' %}
                <td>{{ p.brand or '-' }}</td>
                <td>{{ p.warranty or '-' }}{% if p.warranty %} months{% endif %}</td>
                {% endif %}
                
                <td>
                    <div class="btn-group btn-group-sm">
                        <a class="btn btn-outline-secondary" href="{{ url_for('edit_product', product_id=p.product_id) }}">Edit</a>
                        <form method="post" action="{{ url_for('delete_product', product_id=p.product_id) }}" class="d-inline">
                            <button class="btn btn-outline-danger" onclick="return confirm('Delete this product?')">Delete</button>
                        </form>
                    </div>
                </td>
            </tr>
            {% endfor %}
        </tbody>
    </table>
</div>
{% endblock %}'''

PRODUCT_FORM_HTML = '''{% extends "base.html" %}
{% block title %}{{ action }} Product{% endblock %}
{% block page_title %}{{ action }} Product{% endblock %}
{% block breadcrumb %}{{ action }} Product{% endblock %}
{% block content %}
<form method="post">
    <div class="row">
        <div class="col-md-6">
            <div class="mb-3">
                <label class="form-label">Name *</label>
                <input class="form-control" name="name" required value="{{ product.name if product else '' }}">
            </div>
        </div>
        <div class="col-md-3">
            <div class="mb-3">
                <label class="form-label">Price *</label>
                <input class="form-control" name="price" type="number" step="0.01" required value="{{ product.price if product else '' }}">
            </div>
        </div>
        <div class="col-md-3">
            <div class="mb-3">
                <label class="form-label">Purchase Price</label>
                <input class="form-control" name="purchase_price" type="number" step="0.01" value="{{ product.purchase_price if product and product.purchase_price is not none else '' }}">
            </div>
        </div>
    </div>

    <div class="row">
        <div class="col-md-4">
            <div class="mb-3">
                <label class="form-label">Quantity in Stock *</label>
                <input class="form-control" name="quantity_in_stock" type="number" required value="{{ product.quantity_in_stock if product else 0 }}">
            </div>
        </div>
        <div class="col-md-4">
            <div class="mb-3">
                <label class="form-label">Category</label>
                <input class="form-control" name="category" value="{{ product.category if product else '' }}" placeholder="e.g., Medicine, Grocery, etc.">
            </div>
        </div>
        <div class="col-md-4">
            <div class="mb-3">
                <label class="form-label">Brand</label>
                <input class="form-control" name="brand" value="{{ product.brand if product else '' }}">
            </div>
        </div>
    </div>

    <!-- Category Specific Fields -->
    <div id="category_specific_fields">
        {% if current_user.tenant %}
            {% if current_user.tenant.shop_category == 'medical' %}
            <div class="row">
                <div class="col-md-6">
                    <div class="mb-3">
                        <label class="form-label">Expiry Date</label>
                        <input type="date" class="form-control" name="expiry_date" 
                               value="{{ product.expiry_date.strftime('%Y-%m-%d') if product and product.expiry_date else '' }}">
                    </div>
                </div>
                <div class="col-md-6">
                    <div class="mb-3">
                        <label class="form-label">Batch Number</label>
                        <input type="text" class="form-control" name="batch_number" 
                               value="{{ product.batch_number if product else '' }}">
                    </div>
                </div>
            </div>
            {% elif current_user.tenant.shop_category == 'clothing' %}
            <div class="row">
                <div class="col-md-4">
                    <div class="mb-3">
                        <label class="form-label">Size</label>
                        <select class="form-control" name="size">
                            <option value="">Select Size</option>
                            <option value="S" {% if product and product.size == 'S' %}selected{% endif %}>Small (S)</option>
                            <option value="M" {% if product and product.size == 'M' %}selected{% endif %}>Medium (M)</option>
                            <option value="L" {% if product and product.size == 'L' %}selected{% endif %}>Large (L)</option>
                            <option value="XL" {% if product and product.size == 'XL' %}selected{% endif %}>Extra Large (XL)</option>
                            <option value="XXL" {% if product and product.size == 'XXL' %}selected{% endif %}>2XL</option>
                            <option value="XXXL" {% if product and product.size == 'XXXL' %}selected{% endif %}>3XL</option>
                            <option value="Free Size" {% if product and product.size == 'Free Size' %}selected{% endif %}>Free Size</option>
                        </select>
                    </div>
                </div>
                <div class="col-md-4">
                    <div class="mb-3">
                        <label class="form-label">Color</label>
                        <input type="text" class="form-control" name="color" 
                               value="{{ product.color if product else '' }}" placeholder="Red, Blue, Black, etc.">
                    </div>
                </div>
                <div class="col-md-4">
                    <div class="mb-3">
                        <label class="form-label">Brand</label>
                        <input type="text" class="form-control" name="brand" 
                               value="{{ product.brand if product else '' }}">
                    </div>
                </div>
            </div>
            {% elif current_user.tenant.shop_category == 'kirana' %}
            <div class="row">
                <div class="col-md-6">
                    <div class="mb-3">
                        <label class="form-label">Weight/Quantity</label>
                        <input type="text" class="form-control" name="weight" 
                               value="{{ product.weight if product else '' }}" placeholder="1kg, 500g, 1L, etc.">
                    </div>
                </div>
                <div class="col-md-6">
                    <div class="mb-3">
                        <label class="form-label">Expiry Date (if applicable)</label>
                        <input type="date" class="form-control" name="expiry_date" 
                               value="{{ product.expiry_date.strftime('%Y-%m-%d') if product and product.expiry_date else '' }}">
                    </div>
                </div>
            </div>
            {% elif current_user.tenant.shop_category == 'electronics' %}
            <div class="row">
                <div class="col-md-4">
                    <div class="mb-3">
                        <label class="form-label">Brand</label>
                        <input type="text" class="form-control" name="brand" 
                               value="{{ product.brand if product else '' }}">
                    </div>
                </div>
                <div class="col-md-4">
                    <div class="mb-3">
                        <label class="form-label">Model Number</label>
                        <input type="text" class="form-control" name="model" 
                               value="{{ product.model if product else '' }}">
                    </div>
                </div>
                <div class="col-md-4">
                    <div class="mb-3">
                        <label class="form-label">Warranty (months)</label>
                        <input type="number" class="form-control" name="warranty" 
                               value="{{ product.warranty if product else '' }}">
                    </div>
                </div>
            </div>
            {% elif current_user.tenant.shop_category == 'mechanical' %}
            <div class="row">
                <div class="col-md-6">
                    <div class="mb-3">
                        <label class="form-label">Brand</label>
                        <input type="text" class="form-control" name="brand" 
                               value="{{ product.brand if product else '' }}">
                    </div>
                </div>
                <div class="col-md-6">
                    <div class="mb-3">
                        <label class="form-label">Specifications</label>
                        <input type="text" class="form-control" name="specifications" 
                               value="{{ product.specifications if product else '' }}" placeholder="Technical specifications">
                    </div>
                </div>
            </div>
            {% endif %}
        {% endif %}
    </div>

    <div class="mt-4">
        <button class="btn btn-primary">{{ action }} Product</button> 
        <a href="{{ url_for('products') }}" class="btn btn-secondary">Cancel</a>
    </div>
</form>
{% endblock %}'''

# Other templates remain similar but with category-specific enhancements
# Due to character limits, I'll include the most critical ones

PRODUCT_LOOKUP_HTML = '''{% extends "base.html" %}
{% block title %}Product Lookup{% endblock %}
{% block page_title %}Product Lookup{% endblock %}
{% block breadcrumb %}Product Lookup{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <h5 class="card-title">Search Products</h5>
        <div class="mb-3">
            <input id="lookup" class="form-control form-control-lg" placeholder="Type product name and press Search">
        </div>
        <button onclick="doSearch()" class="btn btn-primary btn-lg w-100">Search</button>
        <div id="results" class="mt-4"></div>
    </div>
</div>

<script>
async function doSearch(){ 
    const q=document.getElementById('lookup').value.trim(); 
    if(!q){ alert('Enter product name'); return; } 
    const res=await fetch('/api/products?q='+encodeURIComponent(q)+'&limit=50'); 
    const data=await res.json(); 
    const container=document.getElementById('results'); 
    container.innerHTML=''; 
    if(data.length===0){ 
        container.innerHTML='<div class="alert alert-info text-center">No products found</div>'; 
        return; 
    } 
    let html='<div class="table-responsive"><table class="table table-striped table-hover"><thead class="table-light"><tr><th>Name</th><th>SKU</th><th>Stock</th><th>Price</th></tr></thead><tbody>'; 
    data.forEach(p=>{ 
        html+=`<tr><td>${p.name}</td><td><code>${p.product_id}</code></td><td><span class="badge ${p.quantity_in_stock <= 10 ? 'bg-warning' : 'bg-success'}">${p.quantity_in_stock}</span></td><td>₹ ${p.price.toFixed(2)}</td></tr>`; 
    }); 
    html+='</tbody></table></div>'; 
    container.innerHTML=html; 
}

// Enable search on Enter key
document.getElementById('lookup').addEventListener('keypress', function(e) {
    if (e.key === 'Enter') {
        doSearch();
    }
});
</script>
{% endblock %}'''

SALES_HTML = '''{% extends "base.html" %}
{% block title %}Sales & Billing{% endblock %}
{% block page_title %}Sales & Billing{% endblock %}
{% block breadcrumb %}Sales History{% endblock %}
{% block page_actions %}
<a href="{{ url_for('new_sale') }}" class="btn btn-primary btn-sm">+ New Sale</a>
{% endblock %}
{% block content %}
<div class="table-responsive">
    <table class="table table-striped table-hover">
        <thead class="table-light">
            <tr>
                <th>Sale ID</th>
                <th>Date</th>
                <th>Customer</th>
                <th>Total</th>
                <th>Paid</th>
                <th>Due</th>
                <th>Actions</th>
            </tr>
        </thead>
        <tbody>
            {% for s in sales %}
            <tr>
                <td><code>{{ s.sale_id }}</code></td>
                <td>{{ s.sale_datetime.strftime('%Y-%m-%d %H:%M') }}</td>
                <td>
                    {% if s.customer %}
                    {{ s.customer.name }} 
                    {% if s.customer.phone %}<br><small class="text-muted">{{ s.customer.phone }}</small>{% endif %}
                    {% else %}-{% endif %}
                </td>
                <td>₹ {{ '%.2f'|format(s.total_price) }}</td>
                <td>₹ {{ '%.2f'|format(s.amount_paid()) }}</td>
                <td>
                    {% if s.due_amount() > 0 %}
                    <span class="badge bg-danger">₹ {{ '%.2f'|format(s.due_amount()) }}</span>
                    {% else %}
                    <span class="badge bg-success">Paid</span>
                    {% endif %}
                </td>
                <td>
                    <a class="btn btn-outline-primary btn-sm" href="{{ url_for('invoice', sale_id=s.sale_id) }}">Invoice</a>
                </td>
            </tr>
            {% endfor %}
        </tbody>
    </table>
</div>
{% endblock %}'''

SALE_FORM_HTML = '''{% extends "base.html" %}
{% block title %}Create New Sale{% endblock %}
{% block page_title %}Create New Sale{% endblock %}
{% block breadcrumb %}New Sale{% endblock %}
{% block content %}
<div class="card mb-3">
    <div class="card-body">
        <div class="row g-2 align-items-end">
            <div class="col-12 col-md-8">
                <label class="form-label small text-muted">Search Product</label>
                <input id="product_search" class="form-control" placeholder="Type product name and press Enter or click Add">
                <div class="small text-muted mt-1">Type name, press Enter or click item from suggestions</div>
                <div id="suggestions" class="list-group mt-1"></div>
            </div>
            <div class="col-12 col-md-4">
                <button class="btn btn-outline-danger w-100" onclick="clearCart()">🗑️ Clear Cart</button>
            </div>
        </div>
    </div>
</div>

<form id="saleForm" method="post" action="{{ url_for('new_sale') }}">
    <input type="hidden" name="cart_json" id="cart_json">
    
    <div class="card mb-3">
        <div class="card-body">
            <h6 class="card-title">Customer Details</h6>
            <div class="row g-2">
                <div class="col-12 col-md-4">
                    <label class="form-label small text-muted">Customer Name *</label>
                    <input id="customer_name" class="form-control" name="customer_name" placeholder="Enter customer name" required>
                </div>
                <div class="col-12 col-md-4">
                    <label class="form-label small text-muted">Mobile Number *</label>
                    <input id="customer_phone" class="form-control" name="customer_phone" placeholder="10 digits mobile number" required>
                </div>
                <div class="col-12 col-md-4">
                    <label class="form-label small text-muted">Comments (Optional)</label>
                    <input class="form-control" name="comments" placeholder="Any additional notes">
                </div>
            </div>
        </div>
    </div>

    <div class="card">
        <div class="card-body">
            <h6 class="card-title">Cart Items</h6>
            <div class="table-responsive">
                <table class="table table-bordered table-sm" id="cart_table">
                    <thead class="table-light">
                        <tr>
                            <th width="40%">Product</th>
                            <th width="15%">Unit Price</th>
                            <th width="15%">Qty</th>
                            <th width="20%">Line Total</th>
                            <th width="10%">Action</th>
                        </tr>
                    </thead>
                    <tbody id="cart_body"></tbody>
                    <tfoot class="table-light">
                        <tr>
                            <td colspan="3" class="text-end"><strong>Total:</strong></td>
                            <td id="cart_total" class="fw-bold text-primary">₹ 0.00</td>
                            <td></td>
                        </tr>
                    </tfoot>
                </table>
            </div>
            
            <div class="d-grid gap-2 d-md-flex justify-content-md-end mt-3">
                <button type="button" class="btn btn-success px-4" onclick="submitSale()">💰 Create Sale & Save</button>
                <a href="{{ url_for('sales') }}" class="btn btn-secondary px-4">❌ Cancel</a>
            </div>
        </div>
    </div>
</form>

<script src="{{ url_for('static', filename='js/sale_cart.js') }}"></script>
<script>
function validName(n){ return /^[A-Za-z\\s]{2,}$/.test(n); }
function validPhone(p){ return /^\\d{10}$/.test(p); }

function submitSale(){
    const name = document.getElementById('customer_name').value.trim();
    const phone = document.getElementById('customer_phone').value.trim();
    
    if(!name){ alert('Customer name is required'); document.getElementById('customer_name').focus(); return; }
    if(!phone){ alert('Customer phone is required'); document.getElementById('customer_phone').focus(); return; }
    if(!validName(name)){ alert('Invalid customer name (letters and spaces only, min 2 chars)'); document.getElementById('customer_name').focus(); return; }
    if(!validPhone(phone)){ alert('Invalid phone: must be 10 digits'); document.getElementById('customer_phone').focus(); return; }
    if(CART.length===0){ alert('Cart is empty. Please add products.'); return; }
    
    const payload = CART.map(x=> ({ product_id: x.product_id, qty: x.qty }));
    document.getElementById('cart_json').value = JSON.stringify(payload);
    document.getElementById('saleForm').submit();
}

document.addEventListener('DOMContentLoaded', function() {
    document.getElementById('product_search').focus();
});
</script>
{% endblock %}'''

INVOICE_HTML = '''{% extends "base.html" %}
{% block title %}Invoice - {{ sale.sale_id }}{% endblock %}
{% block page_title %}Invoice: {{ sale.sale_id }}{% endblock %}
{% block breadcrumb %}Invoice{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <div class="row mb-4">
            <div class="col-md-6">
                <h4>🏪 ShopManager</h4>
                <p class="mb-1"><strong>Sale ID:</strong> {{ sale.sale_id }}</p>
                <p class="mb-1"><strong>Date:</strong> {{ sale.sale_datetime.strftime('%Y-%m-%d %H:%M') }}</p>
            </div>
            <div class="col-md-6 text-end">
                <h5>Invoice</h5>
                {% if sale.customer %}
                <p class="mb-1"><strong>Customer:</strong> {{ sale.customer.name }}</p>
                {% if sale.customer.phone %}<p class="mb-1"><strong>Phone:</strong> {{ sale.customer.phone }}</p>{% endif %}
                {% else %}
                <p class="mb-1"><strong>Customer:</strong> Walk-in Customer</p>
                {% endif %}
            </div>
        </div>

        {% if sale.comments %}
        <div class="alert alert-info mb-3">
            <strong>Note:</strong> {{ sale.comments }}
        </div>
        {% endif %}

        <div class="table-responsive mb-4">
            <table class="table table-bordered">
                <thead class="table-light">
                    <tr>
                        <th>Product</th>
                        <th>Qty</th>
                        <th>Unit Price</th>
                        <th>Line Total</th>
                    </tr>
                </thead>
                <tbody>
                    {% for it in items %}
                    <tr>
                        <td>{{ it.product_name }}</td>
                        <td>{{ it.quantity_sold }}</td>
                        <td>₹ {{ '%.2f'|format(it.unit_price) }}</td>
                        <td>₹ {{ '%.2f'|format(it.line_total) }}</td>
                    </tr>
                    {% endfor %}
                </tbody>
                <tfoot class="table-light">
                    <tr>
                        <td colspan="3" class="text-end"><strong>Total:</strong></td>
                        <td><strong>₹ {{ '%.2f'|format(sale.total_price) }}</strong></td>
                    </tr>
                    <tr>
                        <td colspan="3" class="text-end"><strong>Paid:</strong></td>
                        <td>₹ {{ '%.2f'|format(sale.amount_paid()) }}</td>
                    </tr>
                    <tr>
                        <td colspan="3" class="text-end"><strong>Due:</strong></td>
                        <td class="{% if sale.due_amount() > 0 %}text-danger{% else %}text-success{% endif %}">
                            ₹ {{ '%.2f'|format(sale.due_amount()) }}
                        </td>
                    </tr>
                </tfoot>
            </table>
        </div>

        <div class="mt-3">
            <button class="btn btn-success" id="collectBtn">Collect Payment</button>
            <a class="btn btn-primary" href="{{ url_for('invoice_pdf', sale_id=sale.sale_id) }}">Download Receipt</a>
        </div>

        <div id="collectBox" style="display:none; margin-top:12px;">
            <div class="card p-3">
                <h6>Collect Payment for {{ sale.sale_id }} — Total ₹ {{ '%.2f'|format(sale.total_price) }}</h6>
                <form id="collectForm">
                    <div class="row">
                        <div class="col-md-3">
                            <label class="form-label">Amount</label>
                            <input id="collect_amount" class="form-control" placeholder="Amount to collect" required>
                        </div>
                        <div class="col-md-3">
                            <label class="form-label">Method</label>
                            <input id="collect_method" class="form-control" placeholder="Method (cash/upi/card)">
                        </div>
                        <div class="col-md-4">
                            <label class="form-label">Note</label>
                            <input id="collect_note" class="form-control" placeholder="Note (optional)">
                        </div>
                        <div class="col-md-2">
                            <label class="form-label">&nbsp;</label>
                            <button type="button" id="collectSubmit" class="btn btn-primary w-100">Record Payment</button>
                        </div>
                    </div>
                </form>
            </div>
        </div>
    </div>
</div>

<script>
document.getElementById('collectBtn').onclick = function(){ 
    document.getElementById('collectBox').style.display = 'block'; 
    window.scrollTo(0, document.body.scrollHeight); 
};

document.getElementById('collectSubmit').onclick = async function(){
    const amt = Number(document.getElementById('collect_amount').value || 0);
    if(!amt || amt<=0){ alert('Enter positive amount'); return; }
    const method = document.getElementById('collect_method').value || null;
    const note = document.getElementById('collect_note').value || null;

    const res = await fetch('{{ url_for("record_payment", sale_id=sale.sale_id) }}', {
        method: 'POST',
        headers: { 'Content-Type':'application/json', 'X-Requested-With':'XMLHttpRequest' },
        body: JSON.stringify({ amount: amt, method: method, note: note })
    });
    const j = await res.json();
    if(j.success){
        alert('Payment recorded successfully');
        location.reload();
    } else {
        alert('Error: ' + (j.error || 'unknown error'));
    }
};
</script>
{% endblock %}'''

LOGIN_HTML = '''{% extends "base.html" %}
{% block title %}Login{% endblock %}
{% block content %}
<div class="row justify-content-center">
    <div class="col-md-6">
        <div class="card">
            <div class="card-body">
                <h2 class="card-title text-center mb-4">Login</h2>
                <form method="post">
                    <div class="mb-3">
                        <label class="form-label">Email</label>
                        <input class="form-control" name="email" type="email" required>
                    </div>
                    <div class="mb-3">
                        <label class="form-label">Password</label>
                        <input class="form-control" name="password" type="password" required>
                    </div>
                    <button class="btn btn-primary w-100">Login</button> 
                    <div class="text-center mt-3">
                        <a href="{{ url_for('register') }}" class="btn btn-link">Don't have an account? Register</a>
                    </div>
                </form>
            </div>
        </div>
    </div>
</div>
{% endblock %}'''

REGISTER_HTML = '''{% extends "base.html" %}
{% block title %}Register{% endblock %}
{% block content %}
<div class="row justify-content-center">
    <div class="col-md-8">
        <div class="card">
            <div class="card-body">
                <h2 class="card-title text-center mb-4">Register Your Shop</h2>
                <form method="post">
                    <div class="row">
                        <div class="col-md-6">
                            <h5>Shop Information</h5>
                            <div class="mb-3">
                                <label class="form-label">Shop Name *</label>
                                <input class="form-control" name="shop_name" required>
                            </div>
                            <div class="mb-3">
                                <label class="form-label">Shop Category *</label>
                                <select class="form-control" name="shop_category" required>
                                    <option value="">Select Category</option>
                                    <option value="kirana">🛒 Kirana Store</option>
                                    <option value="medical">💊 Medical Store</option>
                                    <option value="clothing">👕 Clothing Store</option>
                                    <option value="electronics">📱 Electronics</option>
                                    <option value="mechanical">🔧 Mechanical</option>
                                    <option value="other">Other</option>
                                </select>
                            </div>
                            <div class="mb-3">
                                <label class="form-label">Mobile Number *</label>
                                <input class="form-control" name="mobile" required>
                            </div>
                        </div>
                        <div class="col-md-6">
                            <h5>Owner Information</h5>
                            <div class="mb-3">
                                <label class="form-label">Owner Name *</label>
                                <input class="form-control" name="owner_name" required>
                            </div>
                            <div class="mb-3">
                                <label class="form-label">Email *</label>
                                <input class="form-control" name="email" type="email" required>
                            </div>
                            <div class="mb-3">
                                <label class="form-label">Password *</label>
                                <input class="form-control" name="password" type="password" required>
                            </div>
                        </div>
                    </div>
                    <button class="btn btn-success w-100 mt-3">Register & Start Free Trial</button>
                    <div class="text-center mt-3">
                        <a href="{{ url_for('login') }}" class="btn btn-link">Already have an account? Login</a>
                    </div>
                </form>
            </div>
        </div>
    </div>
</div>
{% endblock %}'''

# Other templates (subscription, profile, customers, etc.) remain similar
# Due to character limits, I'll skip them but they work the same way

ADMIN_DASHBOARD_HTML = '''{% extends "base.html" %}
{% block title %}Admin Dashboard{% endblock %}
{% block page_title %}👑 Super Admin Dashboard{% endblock %}
{% block breadcrumb %}Admin Dashboard{% endblock %}
{% block content %}
<div class="row mb-4">
    <div class="col-md-4">
        <div class="card bg-primary text-white">
            <div class="card-body text-center">
                <h4>{{ total_shops }}</h4>
                <p class="mb-0">Total Shops</p>
            </div>
        </div>
    </div>
    <div class="col-md-4">
        <div class="card bg-success text-white">
            <div class="card-body text-center">
                <h4>{{ active_shops }}</h4>
                <p class="mb-0">Active Shops</p>
            </div>
        </div>
    </div>
    <div class="col-md-4">
        <div class="card bg-info text-white">
            <div class="card-body text-center">
                <h4>₹{{ "%.2f"|format(total_revenue) }}</h4>
                <p class="mb-0">Total Revenue</p>
            </div>
        </div>
    </div>
</div>

<div class="row">
    <div class="col-md-6">
        <div class="card">
            <div class="card-body">
                <h5 class="card-title">Shop Categories</h5>
                <table class="table table-sm">
                    <thead>
                        <tr>
                            <th>Category</th>
                            <th class="text-end">Shops</th>
                        </tr>
                    </thead>
                    <tbody>
                        {% for category, count in category_stats %}
                        <tr>
                            <td>
                                {% if category == 'clothing' %}👕 Clothing
                                {% elif category == 'medical' %}💊 Medical  
                                {% elif category == 'electronics' %}📱 Electronics
                                {% elif category == 'kirana' %}🛒 Kirana
                                {% elif category == 'mechanical' %}🔧 Mechanical
                                {% else %}{{ category|title }}{% endif %}
                            </td>
                            <td class="text-end">{{ count }}</td>
                        </tr>
                        {% endfor %}
                    </tbody>
                </table>
            </div>
        </div>
    </div>

    <div class="col-md-6">
        <div class="card">
            <div class="card-body">
                <h5 class="card-title">Recent Shops</h5>
                <div class="table-responsive">
                    <table class="table table-sm">
                        <thead>
                            <tr>
                                <th>Shop Name</th>
                                <th>Category</th>
                                <th>Plan</th>
                            </tr>
                        </thead>
                        <tbody>
                            {% for shop in recent_shops %}
                            <tr>
                                <td>{{ shop.shop_name }}</td>
                                <td><span class="badge bg-secondary">{{ shop.shop_category|title }}</span></td>
                                <td><span class="badge bg-primary">{{ shop.subscription_plan|title }}</span></td>
                            </tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>
</div>

<div class="row mt-4">
    <div class="col-12">
        <div class="card">
            <div class="card-body">
                <div class="d-flex justify-content-between align-items-center">
                    <h5 class="card-title">All Shops</h5>
                    <a href="{{ url_for('admin_shops_list') }}" class="btn btn-sm btn-primary">View All Shops</a>
                </div>
            </div>
        </div>
    </div>
</div>
{% endblock %}'''

PROFILE_Html = '''{% extends "base.html" %}
{% block title %}Profile Management{% endblock %}
{% block page_title %}Profile Management{% endblock %}
{% block breadcrumb %}Profile{% endblock %}
{% block content %}
<div class="row">
    <div class="col-12 col-lg-8">
        <div class="card">
            <div class="card-body">
                <h5 class="card-title">Profile Information</h5>
                <form method="post" action="{{ url_for('update_profile') }}">
                    <div class="row mb-3">
                        <div class="col-md-6">
                            <label class="form-label">Full Name</label>
                            <input type="text" class="form-control" name="name" value="{{ current_user.name }}" required>
                        </div>
                        <div class="col-md-6">
                            <label class="form-label">Email Address</label>
                            <input type="email" class="form-control" value="{{ current_user.email }}" disabled>
                            <small class="text-muted">Email cannot be changed</small>
                        </div>
                    </div>
                    
                    <div class="row mb-3">
                        <div class="col-md-6">
                            <label class="form-label">Current Password</label>
                            <input type="password" class="form-control" name="current_password" placeholder="Enter current password to make changes">
                        </div>
                        <div class="col-md-6">
                            <label class="form-label">New Password</label>
                            <input type="password" class="form-control" name="new_password" placeholder="Leave blank to keep current">
                        </div>
                    </div>
                    
                    <button type="submit" class="btn btn-primary">Update Profile</button>
                </form>
            </div>
        </div>
    </div>
    
    <div class="col-12 col-lg-4">
        <div class="card">
            <div class="card-body text-center">
                <h5 class="card-title">Profile Picture</h5>
                {% if current_user.profile_picture %}
                <img src="{{ current_user.profile_picture }}" class="rounded-circle mb-3" style="width: 150px; height: 150px; object-fit: cover;">
                {% else %}
                <div class="bg-primary rounded-circle d-inline-flex align-items-center justify-content-center mb-3" style="width: 150px; height: 150px;">
                    <span class="text-white fw-bold fs-1">{{ current_user.name[0]|upper }}</span>
                </div>
                {% endif %}
                
                <form method="post" action="{{ url_for('upload_profile_picture') }}" enctype="multipart/form-data">
                    <div class="mb-3">
                        <input class="form-control" type="file" name="profile_picture" accept="image/*" required>
                    </div>
                    <button type="submit" class="btn btn-success w-100">Upload New Picture</button>
                </form>
                
                {% if current_user.profile_picture %}
                <form method="post" action="{{ url_for('remove_profile_picture') }}" class="mt-2">
                    <button type="submit" class="btn btn-outline-danger w-100" onclick="return confirm('Remove profile picture?')">Remove Picture</button>
                </form>
                {% endif %}
            </div>
        </div>
        
        <div class="card mt-3">
            <div class="card-body">
                <h5 class="card-title">Subscription Status</h5>
                {% if current_user.role == 'super_admin' %}
                <div class="alert alert-info">
                    <strong>Super Admin Account</strong><br>
                    Full access to all features
                </div>
                {% elif current_user.subscription and current_user.subscription.is_active() %}
                <div class="alert alert-success">
                    <strong>Active</strong><br>
                    Plan: {{ current_user.subscription.plan }}<br>
                    Expires: {{ current_user.subscription.end_date.strftime('%d/%m/%Y') }}<br>
                    Days Left: {{ current_user.subscription.days_left() }}
                </div>
                <a href="{{ url_for('subscription') }}" class="btn btn-outline-primary w-100">Manage Subscription</a>
                {% else %}
                <div class="alert alert-warning">
                    <strong>No Active Subscription</strong>
                </div>
                <a href="{{ url_for('subscription') }}" class="btn btn-primary w-100">Get Subscription</a>
                {% endif %}
            </div>
        </div>
    </div>
</div>
{% endblock %}'''

SUBSCRIPTION_HTML = '''{% extends "base.html" %}
{% block title %}Subscription Management{% endblock %}
{% block page_title %}Subscription Management{% endblock %}
{% block breadcrumb %}Subscription{% endblock %}
{% block content %}
<div class="row">
    <div class="col-12 col-lg-8">
        <div class="card">
            <div class="card-body">
                <h5 class="card-title">Current Subscription</h5>
                {% if subscription %}
                <div class="row">
                    <div class="col-md-6">
                        <p><strong>Plan:</strong> {{ subscription.plan }}</p>
                        <p><strong>Start Date:</strong> {{ subscription.start_date.strftime('%Y-%m-%d') }}</p>
                        <p><strong>End Date:</strong> {{ subscription.end_date.strftime('%Y-%m-%d') }}</p>
                    </div>
                    <div class="col-md-6">
                        <p><strong>Status:</strong> 
                            {% if subscription.is_active() %}
                            <span class="badge bg-success">Active</span>
                            {% else %}
                            <span class="badge bg-danger">Expired</span>
                            {% endif %}
                        </p>
                        <p><strong>Days Left:</strong> {{ subscription.days_left() }}</p>
                    </div>
                </div>
                {% else %}
                <div class="alert alert-warning">
                    <strong>No subscription found.</strong>
                </div>
                {% endif %}
            </div>
        </div>

        <div class="card mt-4">
            <div class="card-body">
                <h5 class="card-title">Available Plans</h5>
                <div class="row">
                    <div class="col-md-4">
                        <div class="card text-center">
                            <div class="card-body">
                                <h5 class="card-title">Basic</h5>
                                <h3 class="text-primary">₹ 499</h3>
                                <p class="text-muted">per month</p>
                                <ul class="list-unstyled">
                                    <li>✓ Up to 100 products</li>
                                    <li>✓ Basic reporting</li>
                                    <li>✓ Email support</li>
                                </ul>
                                <button class="btn btn-outline-primary w-100">Choose Plan</button>
                            </div>
                        </div>
                    </div>
                    <div class="col-md-4">
                        <div class="card text-center border-primary">
                            <div class="card-body">
                                <h5 class="card-title">Professional</h5>
                                <h3 class="text-primary">₹ 999</h3>
                                <p class="text-muted">per month</p>
                                <ul class="list-unstyled">
                                    <li>✓ Unlimited products</li>
                                    <li>✓ Advanced analytics</li>
                                    <li>✓ Priority support</li>
                                    <li>✓ Export capabilities</li>
                                </ul>
                                <button class="btn btn-primary w-100">Choose Plan</button>
                            </div>
                        </div>
                    </div>
                    <div class="col-md-4">
                        <div class="card text-center">
                            <div class="card-body">
                                <h5 class="card-title">Enterprise</h5>
                                <h3 class="text-primary">₹ 1999</h3>
                                <p class="text-muted">per month</p>
                                <ul class="list-unstyled">
                                    <li>✓ Everything in Pro</li>
                                    <li>✓ Custom features</li>
                                    <li>✓ Dedicated support</li>
                                    <li>✓ API access</li>
                                </ul>
                                <button class="btn btn-outline-primary w-100">Choose Plan</button>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>
    
    <div class="col-12 col-lg-4">
        <div class="card">
            <div class="card-body">
                <h5 class="card-title">Quick Actions</h5>
                <a href="{{ url_for('profile') }}" class="btn btn-outline-primary w-100 mb-2">👤 Update Profile</a>
                <a href="{{ url_for('dashboard') }}" class="btn btn-outline-secondary w-100 mb-2">📊 Go to Dashboard</a>
            </div>
        </div>
        
        <div class="card mt-3">
            <div class="card-body">
                <h5 class="card-title">Need Help?</h5>
                <p class="small text-muted">Contact our support team for assistance with your subscription.</p>
                <ul class="list-unstyled small">
                    <li>📧 support@shopmanager.com</li>
                    <li>📞 +91-9876543210</li>
                    <li>🕒 Mon-Fri, 9AM-6PM</li>
                </ul>
            </div>
        </div>
    </div>
</div>
{% endblock %}'''

CUSTOMER_HTML = '''{% extends "base.html" %}
{% block title %}Customer Management{% endblock %}
{% block page_title %}Customer Management{% endblock %}
{% block breadcrumb %}Customer History{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <h5 class="card-title">All Customers</h5>
        <div class="table-responsive">
            <table class="table table-striped table-hover">
                <thead class="table-light">
                    <tr>
                        <th>Name</th>
                        <th>Phone</th>
                        <th>Balance</th>
                        <th>Joined</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    {% for c in customers %}
                    <tr>
                        <td>{{ c.name }}</td>
                        <td>{{ c.phone or '-' }}</td>
                        <td>
                            {% set bal=c.balance() %}
                            {% if bal>0 %}
                            <span class="badge bg-danger">₹ {{ '%.2f'|format(bal) }} Due</span>
                            {% elif bal<0 %}
                            <span class="badge bg-success">₹ {{ '%.2f'|format(-bal) }} Advance</span>
                            {% else %}
                            <span class="badge bg-secondary">₹ 0.00</span>
                            {% endif %}
                        </td>
                        <td>{{ c.created_at.strftime('%Y-%m-%d') }}</td>
                        <td>
                            <a class="btn btn-outline-primary btn-sm" href="{{ url_for('view_customer', customer_id=c.customer_id) }}">View</a>
                        </td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>
</div>
{% endblock %}'''

CUSTOMER_VIEW_HTML = '''{% extends "base.html" %}
{% block title %}Customer: {{ customer.name }}{% endblock %}
{% block page_title %}Customer: {{ customer.name }}{% endblock %}
{% block breadcrumb %}Customer Details{% endblock %}
{% block content %}
<div class="row">
    <div class="col-md-4">
        <div class="card">
            <div class="card-body">
                <h5 class="card-title">Customer Information</h5>
                <p><strong>Name:</strong> {{ customer.name }}</p>
                <p><strong>Phone:</strong> {{ customer.phone or '-' }}</p>
                <p><strong>Current Balance:</strong> 
                    {% set bal=customer.balance() %}
                    {% if bal>0 %}
                    <span class="text-danger">₹ {{ '%.2f'|format(bal) }} (Due)</span>
                    {% elif bal<0 %}
                    <span class="text-success">₹ {{ '%.2f'|format(-bal) }} (Advance)</span>
                    {% else %}
                    ₹ 0.00
                    {% endif %}
                </p>
                <p><strong>Member Since:</strong> {{ customer.created_at.strftime('%Y-%m-%d') }}</p>
            </div>
        </div>
    </div>
    <div class="col-md-8">
        <div class="card">
            <div class="card-body">
                <h5 class="card-title">Sales History</h5>
                <div class="table-responsive">
                    <table class="table table-striped">
                        <thead>
                            <tr>
                                <th>Sale ID</th>
                                <th>Date</th>
                                <th>Total</th>
                                <th>Paid</th>
                                <th>Due</th>
                                <th>Actions</th>
                            </tr>
                        </thead>
                        <tbody>
                            {% for s in sales %}
                            <tr>
                                <td><code>{{ s.sale_id }}</code></td>
                                <td>{{ s.sale_datetime.strftime('%Y-%m-%d %H:%M') }}</td>
                                <td>₹ {{ '%.2f'|format(s.total_price) }}</td>
                                <td>₹ {{ '%.2f'|format(s.amount_paid()) }}</td>
                                <td>
                                    {% if s.due_amount() > 0 %}
                                    <span class="badge bg-danger">₹ {{ '%.2f'|format(s.due_amount()) }}</span>
                                    {% else %}
                                    <span class="badge bg-success">Paid</span>
                                    {% endif %}
                                </td>
                                <td>
                                    <a class="btn btn-outline-primary btn-sm" href="{{ url_for('invoice', sale_id=s.sale_id) }}">Invoice</a>
                                </td>
                            </tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <div class="card mt-3">
            <div class="card-body">
                <h5 class="card-title">Payment History</h5>
                <div class="table-responsive">
                    <table class="table table-striped">
                        <thead>
                            <tr>
                                <th>Payment ID</th>
                                <th>Date</th>
                                <th>Amount</th>
                                <th>Method</th>
                                <th>Note</th>
                            </tr>
                        </thead>
                        <tbody>
                            {% for p in payments %}
                            <tr>
                                <td><code>{{ p.payment_id }}</code></td>
                                <td>{{ p.created_at.strftime('%Y-%m-%d %H:%M') }}</td>
                                <td>₹ {{ '%.2f'|format(p.amount) }}</td>
                                <td>{{ p.method or '-' }}</td>
                                <td>{{ p.note or '-' }}</td>
                            </tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>
</div>
{% endblock %}'''

SEARCH_CUSTOMERS_HTML = '''{% extends "base.html" %}
{% block title %}Search Customers{% endblock %}
{% block page_title %}Search Customers{% endblock %}
{% block breadcrumb %}Search Customers{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <h5 class="card-title">Search Customers</h5>
        <form method="get" action="{{ url_for('search_customers') }}" class="mb-4">
            <div class="row">
                <div class="col-md-8">
                    <input class="form-control" name="q" placeholder="Search by name or phone" value="{{ q }}">
                </div>
                <div class="col-md-4">
                    <button class="btn btn-primary w-100">Search</button>
                </div>
            </div>
        </form>
        
        {% if results is defined %}
            <h5>Results for '{{ q }}'</h5>
            {% if results|length == 0 %}
                <div class="alert alert-info">
                    No customers found matching your search.
                </div>
            {% else %}
                <div class="table-responsive">
                    <table class="table table-striped">
                        <thead>
                            <tr>
                                <th>Name</th>
                                <th>Phone</th>
                                <th>Balance</th>
                                <th>Actions</th>
                            </tr>
                        </thead>
                        <tbody>
                            {% for c in results %}
                            <tr>
                                <td>{{ c.name }}</td>
                                <td>{{ c.phone or '-' }}</td>
                                <td>
                                    {% set bal=c.balance() %}
                                    {% if bal>0 %}
                                    <span class="badge bg-danger">₹ {{ '%.2f'|format(bal) }} Due</span>
                                    {% elif bal<0 %}
                                    <span class="badge bg-success">₹ {{ '%.2f'|format(-bal) }} Advance</span>
                                    {% else %}
                                    <span class="badge bg-secondary">₹ 0.00</span>
                                    {% endif %}
                                </td>
                                <td>
                                    <a class="btn btn-outline-primary btn-sm" href="{{ url_for('view_customer', customer_id=c.customer_id) }}">View Details</a>
                                </td>
                            </tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            {% endif %}
        {% endif %}
    </div>
</div>
{% endblock %}'''

CUSTOMER_DUES_HTML = '''{% extends "base.html" %}
{% block title %}Customers with Due{% endblock %}
{% block page_title %}Customers with Due{% endblock %}
{% block breadcrumb %}Customers with Due{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <h5 class="card-title">Customers with Outstanding Dues</h5>
        <div class="table-responsive">
            <table class="table table-striped table-hover">
                <thead class="table-light">
                    <tr>
                        <th>Name</th>
                        <th>Phone</th>
                        <th>Due Amount</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    {% for c in customers %}
                    {% set bal=c.balance() %}
                    {% if bal>0 %}
                    <tr>
                        <td>{{ c.name }}</td>
                        <td>{{ c.phone or '-' }}</td>
                        <td class="text-danger fw-bold">₹ {{ '%.2f'|format(bal) }}</td>
                        <td>
                            <a class="btn btn-outline-primary btn-sm" href="{{ url_for('view_customer', customer_id=c.customer_id) }}">View Details</a>
                        </td>
                    </tr>
                    {% endif %}
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>
</div>
{% endblock %}'''

CUSTOMER_ADVANCE_HTML = '''{% extends "base.html" %}
{% block title %}Customers with Due{% endblock %}
{% block page_title %}Customers with Due{% endblock %}
{% block breadcrumb %}Customers with Due{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <h5 class="card-title">Customers with Outstanding Dues</h5>
        <div class="table-responsive">
            <table class="table table-striped table-hover">
                <thead class="table-light">
                    <tr>
                        <th>Name</th>
                        <th>Phone</th>
                        <th>Due Amount</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    {% for c in customers %}
                    {% set bal=c.balance() %}
                    {% if bal>0 %}
                    <tr>
                        <td>{{ c.name }}</td>
                        <td>{{ c.phone or '-' }}</td>
                        <td class="text-danger fw-bold">₹ {{ '%.2f'|format(bal) }}</td>
                        <td>
                            <a class="btn btn-outline-primary btn-sm" href="{{ url_for('view_customer', customer_id=c.customer_id) }}">View Details</a>
                        </td>
                    </tr>
                    {% endif %}
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>
</div>
{% endblock %}'''



ADMIN_SHOPS_LIST_HTML = '''{% extends "base.html" %}
{% block title %}All Shops{% endblock %}
{% block page_title %}All Shops Management{% endblock %}
{% block breadcrumb %}Shops List{% endblock %}
{% block content %}
<div class="card">
    <div class="card-body">
        <div class="d-flex justify-content-between align-items-center mb-3">
            <h5 class="card-title">All Shops ({{ shops|length }})</h5>
        </div>
        
        <div class="table-responsive">
            <table class="table table-striped">
                <thead>
                    <tr>
                        <th>Shop Name</th>
                        <th>Category</th>
                        <th>Owner</th>
                        <th>Contact</th>
                        <th>Plan</th>
                        <th>Revenue</th>
                        <th>Joined</th>
                    </tr>
                </thead>
                <tbody>
                    {% for shop in shops %}
                    <tr>
                        <td>
                            <strong>{{ shop.shop_name }}</strong>
                            {% if shop.city %}<br><small class="text-muted">{{ shop.city }}</small>{% endif %}
                        </td>
                        <td>
                            <span class="badge bg-secondary">{{ shop.shop_category|title }}</span>
                        </td>
                        <td>{{ shop.owner_name }}</td>
                        <td>
                            {{ shop.mobile }}<br>
                            <small class="text-muted">{{ shop.email }}</small>
                        </td>
                        <td>
                            <span class="badge bg-primary">{{ shop.subscription_plan|title }}</span>
                        </td>
                        <td>
                            <strong>₹{{ "%.2f"|format(shop.total_revenue) }}</strong><br>
                            <small class="text-muted">{{ shop.total_sales_count }} sales</small>
                        </td>
                        <td>{{ shop.created_at.strftime('%d/%m/%Y') }}</td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>
</div>
{% endblock %}'''

CSS_CONTENT = '''/* custom.css */
body { 
    font-family: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial; 
    font-size: 14px;
    background-color: #f8f9fa;
}

.sidebar { 
    min-height: auto; 
    border-bottom: 1px solid #dee2e6;
}

@media (min-width: 992px) {
    .sidebar { 
        min-height: 100vh; 
        border-bottom: none;
        border-right: 1px solid #dee2e6;
        box-shadow: 2px 0 4px rgba(0,0,0,0.05);
    }
}

.navbar-brand {
    font-weight: 600;
}

.sidebar-link {
    padding: 0.75rem 1rem;
    border-radius: 0.375rem;
    margin-bottom: 0.25rem;
    color: #495057;
    font-weight: 500;
    transition: all 0.2s ease;
    border: none;
    text-decoration: none;
    display: block;
}

.sidebar-link:hover {
    background-color: #e9ecef;
    color: #000;
    transform: translateX(5px);
}

.sidebar-link.active {
    background-color: #0d6efd;
    color: white !important;
}

.offcanvas-start {
    width: 300px;
}

.offcanvas-header {
    border-bottom: 1px solid rgba(255,255,255,0.1);
}

.rounded-circle {
    box-shadow: 0 2px 4px rgba(0,0,0,0.1);
}

@media (max-width: 991.98px) {
    .navbar-brand {
        font-weight: 600;
    }
    
    .offcanvas-body .nav-link {
        padding: 1rem 1.25rem;
        border-bottom: 1px solid #f8f9fa;
        font-size: 1rem;
    }
    
    .offcanvas-body .nav-link:last-child {
        border-bottom: none;
    }
    
    .offcanvas-body .dropdown-divider {
        margin: 0.5rem 0;
    }
}

.btn-sm {
    padding: 0.375rem 0.75rem;
    font-size: 0.875rem;
}

.navbar-text small {
    font-size: 0.875rem;
}

.badge {
    font-size: 0.7em;
}

.offcanvas {
    transition: transform 0.3s ease-in-out;
}

main {
    background-color: #f8f9fa;
    min-height: calc(100vh - 56px);
}

.page-header {
    background: white;
    padding: 1.5rem;
    border-radius: 0.5rem;
    box-shadow: 0 1px 3px rgba(0,0,0,0.1);
    margin-bottom: 1.5rem;
}

.table-responsive {
    font-size: 0.875rem;
}

.card {
    box-shadow: 0 0.125rem 0.25rem rgba(0, 0, 0, 0.075);
    margin-bottom: 1rem;
    border: 1px solid rgba(0,0,0,0.125);
}

.form-control, .btn {
    font-size: 0.875rem;
}

.dashboard-card {
    min-height: 120px;
}

.chart-container {
    position: relative;
    height: 240px;
    width: 100%;
}

@media (max-width: 576px) {
    .chart-container {
        height: 200px;
    }
}

#suggestions { 
    max-height: 250px; 
    overflow: auto; 
    font-size: 0.875rem;
}

.qty-input {
    min-width: 70px;
}

.alert {
    font-size: 0.875rem;
    margin-bottom: 1rem;
}

.text-danger { color: #dc3545 !important; }
.text-success { color: #198754 !important; }

.loading {
    opacity: 0.6;
    pointer-events: none;
}

.form-group {
    margin-bottom: 1rem;
}

.breadcrumb {
    background: transparent;
    padding: 0;
    margin-bottom: 0;
}

.breadcrumb-item a {
    color: #6c757d;
    text-decoration: none;
}

.breadcrumb-item.active {
    color: #495057;
}

.table-hover tbody tr:hover {
    background-color: rgba(0, 0, 0, 0.075);
}'''

SALE_CART_JS = '''let CART = []; 
const SUGGEST_LIMIT=20; 
const suggestionsEl=document.getElementById('suggestions'); 
const searchInput=document.getElementById('product_search');

async function fetchSuggestions(q){ 
    if(!q) return []; 
    const res=await fetch('/api/products?q='+encodeURIComponent(q)+'&limit='+SUGGEST_LIMIT); 
    return await res.json(); 
}

if (searchInput) {
  searchInput.addEventListener('keyup', async (e)=>{ 
    const q=e.target.value.trim(); 
    if(e.key==='Enter'){ 
        e.preventDefault(); 
        const list=await fetchSuggestions(q); 
        if(list.length>0){ 
            addProductToCart(list[0]); 
            searchInput.value=''; 
            suggestionsEl.innerHTML=''; 
        } 
        return; 
    } 
    if(q.length<1){ 
        suggestionsEl.innerHTML=''; 
        return; 
    } 
    const list=await fetchSuggestions(q); 
    suggestionsEl.innerHTML=''; 
    list.forEach(p=>{ 
        const a=document.createElement('a'); 
        a.href='#'; 
        a.className='list-group-item list-group-item-action'; 
        a.textContent=p.name+' (₹'+p.price.toFixed(2)+', stock:'+p.quantity_in_stock+')'; 
        a.onclick=(ev)=>{ 
            ev.preventDefault(); 
            addProductToCart(p); 
            searchInput.value=''; 
            suggestionsEl.innerHTML=''; 
        }; 
        suggestionsEl.appendChild(a); 
    }); 
  });
}

function addProductToCart(p){ 
    const existing=CART.find(x=>x.product_id===p.product_id); 
    if(existing){ 
        existing.qty+=1; 
        existing.line_total=existing.qty*existing.unit_price; 
    } else { 
        CART.push({
            product_id:p.product_id,
            name:p.name,
            unit_price:Number(p.price),
            qty:1,
            line_total:Number(p.price)
        }); 
    } 
    renderCart(); 
}

function renderCart(){ 
    const tbody=document.getElementById('cart_body'); 
    if(!tbody) return; 
    tbody.innerHTML=''; 
    let total=0; 
    CART.forEach((it,idx)=>{ 
        const tr=document.createElement('tr'); 
        tr.innerHTML=`<td>${it.name}</td>
                     <td>₹ ${it.unit_price.toFixed(2)}</td>
                     <td><input type="number" min="1" class="form-control qty-input" data-idx="${idx}" value="${it.qty}" style="width:100px"></td>
                     <td>₹ ${it.line_total.toFixed(2)}</td>
                     <td><button class="btn btn-sm btn-danger" data-idx="${idx}">Remove</button></td>`; 
        tbody.appendChild(tr); 
        total+=it.line_total; 
    }); 
    const totalEl=document.getElementById('cart_total'); 
    if(totalEl) totalEl.textContent='₹ '+total.toFixed(2); 
    attachCartEvents(); 
}

function attachCartEvents(){ 
    document.querySelectorAll('.qty-input').forEach(inp=>{ 
        inp.onchange=(e)=>{ 
            const idx=e.target.dataset.idx; 
            let v=parseInt(e.target.value)||1; 
            CART[idx].qty=v; 
            CART[idx].line_total=CART[idx].unit_price*v; 
            renderCart(); 
        }; 
    }); 
    document.querySelectorAll('button.btn-danger').forEach(btn=>{ 
        btn.onclick=(e)=>{ 
            const idx=e.target.dataset.idx; 
            CART.splice(idx,1); 
            renderCart(); 
        }; 
    }); 
}

function clearCart(){ 
    CART=[]; 
    renderCart(); 
}'''

# ---------- ROUTES ----------
@app.route('/')
@login_required
def dashboard():
    if current_user.role == RoleEnum.SUPER_ADMIN:
        return redirect(url_for('admin_dashboard'))
    
    tenant = current_user.tenant
    total_revenue = db.session.query(db.func.coalesce(db.func.sum(Sale.total_price),0.0)).filter(
        Sale.tenant_id == current_user.tenant_id
    ).scalar() or 0.0
    
    total_cost = db.session.query(db.func.coalesce(db.func.sum(Sale.total_cost),0.0)).filter(
        Sale.tenant_id == current_user.tenant_id
    ).scalar() or 0.0
    
    total_profit = total_revenue - total_cost
    total_items_sold = db.session.query(db.func.coalesce(db.func.sum(SaleItem.quantity_sold),0)).filter(
        SaleItem.tenant_id == current_user.tenant_id
    ).scalar() or 0
    
    total_bills = db.session.query(db.func.count(Sale.sale_id)).filter(
        Sale.tenant_id == current_user.tenant_id
    ).scalar() or 0
    
    total_products = db.session.query(db.func.count(Product.product_id)).filter(
        Product.tenant_id == current_user.tenant_id
    ).scalar() or 0
    
    total_customers = db.session.query(db.func.count(Customer.customer_id)).filter(
        Customer.tenant_id == current_user.tenant_id
    ).scalar() or 0
    
    # Category-specific alerts
    alerts = []
    current_date = datetime.utcnow().date()
    expiry_warning_date = current_date + timedelta(days=30)
    
    if tenant.shop_category == 'medical':
        # Expiry alerts for medical shops
        expiring_soon = Product.query.filter(
            Product.tenant_id == current_user.tenant_id,
            Product.expiry_date <= expiry_warning_date,
            Product.expiry_date >= current_date
        ).all()
        
        for product in expiring_soon:
            days_left = (product.expiry_date - current_date).days
            alerts.append({
                'type': 'warning',
                'message': f'{product.name} expires in {days_left} days',
                'product': product
            })
        
        # Expired products
        expired = Product.query.filter(
            Product.tenant_id == current_user.tenant_id,
            Product.expiry_date < current_date
        ).all()
        
        for product in expired:
            alerts.append({
                'type': 'danger',
                'message': f'{product.name} has EXPIRED!',
                'product': product
            })
    
    elif tenant.shop_category == 'clothing':
        # Size-wise stock alerts for clothing
        low_size_stock = Product.query.filter(
            Product.tenant_id == current_user.tenant_id,
            Product.quantity_in_stock <= 5
        ).all()
        
        for product in low_size_stock:
            alerts.append({
                'type': 'warning',
                'message': f'Low stock: {product.name} ({product.size}) - only {product.quantity_in_stock} left',
                'product': product
            })
    
    # Common low stock alert for all shops
    low_stock = Product.query.filter(
        Product.tenant_id == current_user.tenant_id,
        Product.quantity_in_stock <= 10
    ).limit(10).all()
    
    # Recent sales
    recent_sales = Sale.query.filter_by(
        tenant_id=current_user.tenant_id
    ).order_by(Sale.sale_datetime.desc()).limit(5).all()
    
    return render_template('dashboard.html', 
                         total_revenue=total_revenue, 
                         total_profit=total_profit,
                         total_items_sold=total_items_sold, 
                         total_bills=total_bills,
                         total_products=total_products,
                         total_customers=total_customers,
                         low_stock=low_stock,
                         recent_sales=recent_sales,
                         category_alerts=alerts,
                         current_date=current_date,
                         expiry_warning_date=expiry_warning_date)

@app.route('/register', methods=['GET','POST'])
def register():
    if request.method=='POST':
        shop_name = request.form.get('shop_name','').strip()
        owner_name = request.form.get('owner_name','').strip()
        shop_category = request.form.get('shop_category','').strip()
        mobile = request.form.get('mobile','').strip()
        email = request.form.get('email','').strip().lower()
        password = request.form.get('password','')
        
        if not all([shop_name, owner_name, shop_category, mobile, email, password]):
            flash('All fields are required','danger')
            return redirect(url_for('register'))
        
        if Tenant.query.filter_by(mobile=mobile).first():
            flash('Mobile number already registered','danger')
            return redirect(url_for('register'))
        
        if Tenant.query.filter_by(email=email).first():
            flash('Email already registered','danger')
            return redirect(url_for('register'))
        
        # Create Tenant (Shop)
        tenant = Tenant(
            shop_name=shop_name,
            owner_name=owner_name,
            shop_category=shop_category,
            mobile=mobile,
            email=email,
            subscription_plan='free-trial',
            subscription_status='active',
            subscription_start=datetime.utcnow(),
            subscription_end=datetime.utcnow() + timedelta(days=7)
        )
        db.session.add(tenant)
        db.session.flush()
        
        # Create User account
        user = User(
            tenant_id=tenant.tenant_id,
            name=owner_name,
            email=email,
            role=RoleEnum.ADMIN
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        
        # Create Subscription
        sub = Subscription(
            tenant_id=tenant.tenant_id,
            plan='free-trial',
            start_date=datetime.utcnow(),
            end_date=datetime.utcnow() + timedelta(days=7),
            status=SubscriptionStatus.ACTIVE
        )
        db.session.add(sub)
        
        db.session.commit()
        
        login_user(user)
        flash('Registration successful! 7-day free trial activated.', 'success')
        return redirect(url_for('dashboard'))
    
    return render_template('register.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method=='POST':
        email = request.form.get('email','').strip().lower()
        pw = request.form.get('password','')
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(pw):
            login_user(user)
            flash('Logged in successfully','success')
            return redirect(url_for('dashboard'))
        flash('Invalid credentials','danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Logged out successfully','info')
    return redirect(url_for('login'))

# ---------- PRODUCT ROUTES ----------
@app.route('/products')
@login_required
@tenant_required
def products():
    products = Product.query.filter_by(tenant_id=current_user.tenant_id).order_by(Product.name).all()
    current_date = datetime.utcnow().date()
    expiry_warning_date = current_date + timedelta(days=30)
    return render_template('products.html', products=products, current_date=current_date, expiry_warning_date=expiry_warning_date)

@app.route('/products/add', methods=['GET','POST'])
@login_required
@tenant_required
def add_product():
    if request.method == 'POST':
        name = request.form.get('name').strip()
        price = float(request.form.get('price') or 0.0)
        pp = request.form.get('purchase_price')
        purchase_price = float(pp) if pp else None
        qty = int(request.form.get('quantity_in_stock') or 0)
        category = request.form.get('category')
        brand = request.form.get('brand')
        
        # Category-specific fields
        expiry_date_str = request.form.get('expiry_date')
        expiry_date = datetime.strptime(expiry_date_str, '%Y-%m-%d').date() if expiry_date_str else None
        size = request.form.get('size')
        color = request.form.get('color')
        weight = request.form.get('weight')
        model = request.form.get('model')
        warranty = request.form.get('warranty')
        specifications = request.form.get('specifications')
        batch_number = request.form.get('batch_number')
        
        p = Product(
            tenant_id=current_user.tenant_id,
            name=name, 
            price=price, 
            purchase_price=purchase_price, 
            quantity_in_stock=qty, 
            category=category,
            brand=brand,
            expiry_date=expiry_date,
            size=size,
            color=color,
            weight=weight,
            model=model,
            warranty=int(warranty) if warranty else None,
            specifications=specifications,
            batch_number=batch_number
        )
        db.session.add(p)
        db.session.commit()
        flash('Product added successfully','success')
        return redirect(url_for('products'))
    return render_template('product_form.html', action='Add', product=None)

@app.route('/products/edit/<product_id>', methods=['GET','POST'])
@login_required
@tenant_required
def edit_product(product_id):
    p = Product.query.filter_by(
        product_id=product_id, 
        tenant_id=current_user.tenant_id
    ).first_or_404()
    
    if request.method=='POST':
        p.name = request.form.get('name').strip()
        p.price = float(request.form.get('price') or 0.0)
        pp = request.form.get('purchase_price')
        p.purchase_price = float(pp) if pp else None
        p.quantity_in_stock = int(request.form.get('quantity_in_stock') or 0)
        p.category = request.form.get('category')
        p.brand = request.form.get('brand')
        
        # Category-specific fields
        expiry_date_str = request.form.get('expiry_date')
        p.expiry_date = datetime.strptime(expiry_date_str, '%Y-%m-%d').date() if expiry_date_str else None
        p.size = request.form.get('size')
        p.color = request.form.get('color')
        p.weight = request.form.get('weight')
        p.model = request.form.get('model')
        warranty = request.form.get('warranty')
        p.warranty = int(warranty) if warranty else None
        p.specifications = request.form.get('specifications')
        p.batch_number = request.form.get('batch_number')
        
        db.session.commit()
        flash('Product updated successfully','success')
        return redirect(url_for('products'))
    return render_template('product_form.html', action='Edit', product=p)

@app.route('/products/delete/<product_id>', methods=['POST'])
@login_required
@tenant_required
def delete_product(product_id):
    p = Product.query.filter_by(
        product_id=product_id, 
        tenant_id=current_user.tenant_id
    ).first_or_404()
    
    db.session.delete(p)
    db.session.commit()
    flash('Product deleted successfully','info')
    return redirect(url_for('products'))

# ---------- SALES ROUTES ----------
@app.route('/sales')
@login_required
@tenant_required
def sales():
    sales = Sale.query.filter_by(tenant_id=current_user.tenant_id).order_by(
        Sale.sale_datetime.desc()
    ).limit(200).all()
    return render_template('sales.html', sales=sales)

@app.route('/sales/new', methods=['GET','POST'])
@login_required
@tenant_required
@subscription_required
def new_sale():
    if request.method=='POST':
        cart_json = request.form.get('cart_json','')
        if not cart_json:
            flash('Cart is empty', 'warning')
            return redirect(url_for('new_sale'))
        
        try:
            items = json.loads(cart_json)
        except Exception:
            flash('Invalid cart data', 'danger')
            return redirect(url_for('new_sale'))
        
        if not items:
            flash('Cart is empty', 'warning')
            return redirect(url_for('new_sale'))

        customer_name = (request.form.get('customer_name') or '').strip()
        customer_phone_raw = (request.form.get('customer_phone') or '').strip()
        customer_phone = clean_phone(customer_phone_raw)
        comments = (request.form.get('comments') or '').strip()

        if not customer_name:
            flash('Customer name is required', 'danger')
            return redirect(url_for('new_sale'))
        
        if not customer_phone:
            flash('Customer phone is required', 'danger')
            return redirect(url_for('new_sale'))
        
        if not valid_customer_name(customer_name):
            flash('Invalid customer name (letters and spaces only, min 2 chars)', 'danger')
            return redirect(url_for('new_sale'))
        
        if not valid_phone_num(customer_phone):
            flash('Invalid phone number (must be 10 digits)', 'danger')
            return redirect(url_for('new_sale'))

        # Find or create customer
        customer = Customer.query.filter_by(
            phone=customer_phone, 
            tenant_id=current_user.tenant_id
        ).first()
        
        if not customer:
            customer = Customer(
                tenant_id=current_user.tenant_id,
                name=customer_name, 
                phone=customer_phone
            )
            db.session.add(customer)
            db.session.flush()

        # Create sale
        sale = Sale(
            tenant_id=current_user.tenant_id,
            total_price=0.0, 
            total_cost=0.0, 
            cashier_id=current_user.user_id,
            customer_id=customer.customer_id, 
            comments=comments or None
        )
        db.session.add(sale)
        db.session.flush()
        
        total_price = 0.0
        total_cost = 0.0
        
        for it in items:
            pid = it.get('product_id')
            qty = int(it.get('qty') or 0)
            
            if qty <= 0:
                db.session.rollback()
                flash('Quantity must be greater than 0','danger')
                return redirect(url_for('new_sale'))
            
            prod = Product.query.filter_by(
                product_id=pid, 
                tenant_id=current_user.tenant_id
            ).first()
            
            if not prod:
                db.session.rollback()
                flash(f'Product not found: {pid}','danger')
                return redirect(url_for('new_sale'))
            
            if prod.quantity_in_stock < qty:
                db.session.rollback()
                flash(f'Insufficient stock for {prod.name} (have {prod.quantity_in_stock})','danger')
                return redirect(url_for('new_sale'))
            
            line_total = prod.price * qty
            line_cost = (prod.purchase_price or 0.0) * qty
            
            si = SaleItem(
                sale_id=sale.sale_id,
                product_id=prod.product_id,
                tenant_id=current_user.tenant_id,
                product_name=prod.name,
                quantity_sold=qty,
                unit_price=prod.price,
                unit_cost=prod.purchase_price,
                line_total=line_total
            )
            db.session.add(si)
            prod.quantity_in_stock -= qty
            total_price += line_total
            total_cost += line_cost
        
        sale.total_price = round(total_price, 2)
        sale.total_cost = round(total_cost, 2)
        db.session.commit()
        
        flash(f'Sale created successfully: {sale.sale_id} (Total: ₹{sale.total_price:.2f})','success')
        return redirect(url_for('sales'))
    
    return render_template('sale_form.html')

# ---------- CUSTOMER ROUTES ----------
@app.route('/customers')
@login_required
@tenant_required
def customers():
    customers = Customer.query.filter_by(tenant_id=current_user.tenant_id).order_by(Customer.name).all()
    return render_template('customers.html', customers=customers)

@app.route('/customers/<customer_id>')
@login_required
@tenant_required
def view_customer(customer_id):
    customer = Customer.query.filter_by(
        customer_id=customer_id, 
        tenant_id=current_user.tenant_id
    ).first_or_404()
    
    sales = Sale.query.filter_by(
        customer_id=customer.customer_id,
        tenant_id=current_user.tenant_id
    ).order_by(Sale.sale_datetime.desc()).all()
    
    payments = Payment.query.filter_by(
        customer_id=customer.customer_id,
        tenant_id=current_user.tenant_id
    ).order_by(Payment.created_at.desc()).all()
    
    payment_summary = customer.get_payment_summary()
    
    return render_template('customer_view.html', customer=customer, sales=sales, payments=payments, payment_summary=payment_summary)

@app.route('/customers/due')
@login_required
@tenant_required
def customers_due():
    customers = Customer.query.filter_by(tenant_id=current_user.tenant_id).order_by(Customer.name).all()
    return render_template('customers_due.html', customers=customers)

@app.route('/customers/advance')
@login_required
@tenant_required
def customers_advance():
    customers = Customer.query.filter_by(tenant_id=current_user.tenant_id).order_by(Customer.name).all()
    return render_template('customers_advance.html', customers=customers)

# ---------- INVOICE & PAYMENT ROUTES ----------
@app.route('/invoice/<sale_id>')
@login_required
@tenant_required
def invoice(sale_id):
    sale = Sale.query.filter_by(
        sale_id=sale_id, 
        tenant_id=current_user.tenant_id
    ).first_or_404()
    
    items = SaleItem.query.filter_by(sale_id=sale_id).all()
    return render_template('invoice.html', sale=sale, items=items)

@app.route('/invoice/<sale_id>/record_payment', methods=['POST'])
@login_required
@tenant_required
def record_payment(sale_id):
    sale = Sale.query.filter_by(
        sale_id=sale_id, 
        tenant_id=current_user.tenant_id
    ).first_or_404()
    
    if request.is_json:
        body = request.get_json()
        amount_raw = body.get('amount')
        method = body.get('method') or None
        note = body.get('note') or None
    else:
        amount_raw = request.form.get('amount','').strip()
        method = request.form.get('method') or None
        note = request.form.get('note') or None
    
    try:
        amount = float(amount_raw)
        if amount <= 0:
            if request.is_json:
                return jsonify({'success': False, 'error': 'Amount must be positive'}), 400
            flash('Payment amount must be positive','danger')
            return redirect(url_for('invoice', sale_id=sale_id))
    except Exception:
        if request.is_json:
            return jsonify({'success': False, 'error': 'Invalid amount'}), 400
        flash('Invalid amount','danger')
        return redirect(url_for('invoice', sale_id=sale_id))
    
    pay = Payment(
        tenant_id=current_user.tenant_id,
        customer_id=sale.customer_id, 
        sale_id=sale.sale_id, 
        amount=round(amount,2), 
        method=method, 
        note=note
    )
    db.session.add(pay)
    db.session.commit()
    
    if request.is_json:
        return jsonify({
            'success': True, 
            'payment_id': pay.payment_id, 
            'amount': pay.amount
        })
    
    flash(f'Payment recorded: ₹{amount:.2f}','success')
    return redirect(url_for('invoice', sale_id=sale_id))

@app.route('/invoice/<sale_id>/pdf')
@login_required
@tenant_required
@subscription_required
def invoice_pdf(sale_id):
    sale = Sale.query.filter_by(
        sale_id=sale_id, 
        tenant_id=current_user.tenant_id
    ).first_or_404()
    
    items = SaleItem.query.filter_by(sale_id=sale_id).all()
    buf = BytesIO()
    width, height = landscape(A6)
    c = canvas.Canvas(buf, pagesize=(width, height))
    c.setFont("Helvetica-Bold", 10)
    margin = 6 * mm
    x = margin; y = height - margin
    c.drawString(x, y, "ShopManager - Receipt")
    c.setFont("Helvetica", 7)
    y -= 8
    c.drawString(x, y, f"Sale ID: {sale.sale_id}")
    y -= 8
    c.drawString(x, y, f"Date: {sale.sale_datetime.strftime('%Y-%m-%d %H:%M')}")
    y -= 8
    if sale.customer:
        c.drawString(x, y, f"Customer: {sale.customer.name} {sale.customer.phone or ''}")
        y -= 8
    if sale.comments:
        c.drawString(x, y, f"Note: {sale.comments[:60]}")
        y -= 8
    c.line(x, y, width - margin, y); y -= 8
    c.setFont("Helvetica-Bold", 8); c.drawString(x, y, "Item"); c.drawString(x+70, y,"QTY"); c.drawString(x+100, y, "Price"); c.drawString(x+135, y, "Total")
    y -= 8; c.setFont("Helvetica", 8)
    for it in items:
        name = (it.product_name[:18] + '...') if len(it.product_name) > 18 else it.product_name
        c.drawString(x, y, name)
        c.drawRightString(x+95, y, str(it.quantity_sold))
        c.drawRightString(x+130, y, f"₹{it.unit_price:.2f}")
        c.drawRightString(width - margin, y, f"₹{it.line_total:.2f}")
        y -= 9
        if y < margin + 20:
            c.showPage(); y = height - margin
    y -= 4; c.line(x, y, width - margin, y); y -= 8
    c.setFont("Helvetica-Bold", 9); c.drawRightString(width - margin, y, f"Total: ₹{sale.total_price:.2f}")
    y -= 12
    c.setFont("Helvetica", 8); c.drawRightString(width - margin, y, f"Paid: ₹{sale.amount_paid():.2f}  Due: ₹{sale.due_amount():.2f}")
    c.showPage(); c.save(); buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"receipt_{sale.sale_id}.pdf", mimetype='application/pdf')

# ---------- ADMIN ROUTES ----------
@app.route('/admin/dashboard')
@login_required
@super_admin_required
def admin_dashboard():
    total_shops = Tenant.query.count()
    active_shops = Tenant.query.filter_by(subscription_status='active').count()
    total_revenue = db.session.query(db.func.coalesce(db.func.sum(Tenant.total_revenue), 0.0)).scalar() or 0.0
    
    category_stats = db.session.query(
        Tenant.shop_category,
        db.func.count(Tenant.tenant_id)
    ).group_by(Tenant.shop_category).all()
    
    recent_shops = Tenant.query.order_by(Tenant.created_at.desc()).limit(5).all()
    
    return render_template('admin_dashboard.html',
                         total_shops=total_shops,
                         active_shops=active_shops,
                         total_revenue=total_revenue,
                         category_stats=category_stats,
                         recent_shops=recent_shops)

@app.route('/admin/shops')
@login_required
@super_admin_required
def admin_shops_list():
    shops = Tenant.query.order_by(Tenant.created_at.desc()).all()
    return render_template('admin_shops_list.html', shops=shops)

# ---------- HELPER FUNCTIONS ----------
def clean_phone(p):
    if not p: return None
    s = re.sub(r'\D','',p)
    return s if s else None

def valid_customer_name(n):
    return bool(re.match(r'^[A-Za-z\s]{2,}$', n or ''))

def valid_phone_num(p):
    return bool(re.match(r'^\d{10}$', p or ''))

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in {'png', 'jpg', 'jpeg', 'gif'}

# ---------- API ENDPOINTS ----------
@app.route('/api/products')
@login_required
def api_products():
    q = request.args.get('q','').strip()
    limit = min(int(request.args.get('limit',20)), 200)
    
    if current_user.role == RoleEnum.SUPER_ADMIN:
        # Super admin can search all products
        if not q:
            return jsonify([])
        pattern = f"%{q}%"
        results = Product.query.filter(Product.name.ilike(pattern)).order_by(Product.name).limit(limit).all()
    else:
        # Tenant users can only search their products
        if not q:
            return jsonify([])
        pattern = f"%{q}%"
        results = Product.query.filter(
            Product.name.ilike(pattern),
            Product.tenant_id == current_user.tenant_id
        ).order_by(Product.name).limit(limit).all()
    
    out = [{
        'product_id': p.product_id, 
        'name': p.name, 
        'price': p.price, 
        'quantity_in_stock': p.quantity_in_stock, 
        'category': p.category
    } for p in results]
    
    return jsonify(out)

@app.route('/api/revenue_30_days')
@login_required
def api_revenue_30_days():
    if current_user.role == RoleEnum.SUPER_ADMIN:
        # Super admin sees all revenue
        today = datetime.utcnow().date()
        start = today - timedelta(days=29)
        labels = []
        values = []
        
        for i in range(30):
            d = start + timedelta(days=i)
            day_start = datetime(d.year, d.month, d.day)
            day_end = day_start + timedelta(days=1)
            total = db.session.query(db.func.coalesce(db.func.sum(Sale.total_price), 0.0)).filter(
                Sale.sale_datetime >= day_start, 
                Sale.sale_datetime < day_end
            ).scalar() or 0.0
            labels.append(d.isoformat())
            values.append(float(total))
    else:
        # Tenant users see only their revenue
        today = datetime.utcnow().date()
        start = today - timedelta(days=29)
        labels = []
        values = []
        
        for i in range(30):
            d = start + timedelta(days=i)
            day_start = datetime(d.year, d.month, d.day)
            day_end = day_start + timedelta(days=1)
            total = db.session.query(db.func.coalesce(db.func.sum(Sale.total_price), 0.0)).filter(
                Sale.sale_datetime >= day_start, 
                Sale.sale_datetime < day_end,
                Sale.tenant_id == current_user.tenant_id
            ).scalar() or 0.0
            labels.append(d.isoformat())
            values.append(float(total))
    
    return jsonify({'labels': labels, 'values': values})

@app.route('/api/best_sellers')
@login_required
def api_best_sellers():
    if current_user.role == RoleEnum.SUPER_ADMIN:
        # Super admin sees all products
        rows = db.session.query(
            SaleItem.product_name,
            db.func.sum(SaleItem.quantity_sold).label("units")
        ).group_by(SaleItem.product_name).order_by(db.desc("units")).limit(10).all()
    else:
        # Tenant users see only their products
        rows = db.session.query(
            SaleItem.product_name,
            db.func.sum(SaleItem.quantity_sold).label("units")
        ).filter(SaleItem.tenant_id == current_user.tenant_id).group_by(
            SaleItem.product_name
        ).order_by(db.desc("units")).limit(10).all()
    
    labels = [r[0] for r in rows]
    values = [int(r[1]) for r in rows]
    return jsonify({'labels': labels, 'values': values})

# ---------- OTHER ROUTES ----------
@app.route('/profile')
@login_required
def profile():
    return render_template('profile.html')

@app.route('/update_profile', methods=['POST'])
@login_required
def update_profile():
    name = request.form.get('name', '').strip()
    current_password = request.form.get('current_password', '')
    new_password = request.form.get('new_password', '')
    
    if not name:
        flash('Name is required', 'danger')
        return redirect(url_for('profile'))
    
    # Update name
    current_user.name = name
    
    # Update password if provided
    if new_password:
        if not current_password:
            flash('Current password is required to change password', 'danger')
            return redirect(url_for('profile'))
        
        if not current_user.check_password(current_password):
            flash('Current password is incorrect', 'danger')
            return redirect(url_for('profile'))
        
        current_user.set_password(new_password)
        flash('Password updated successfully', 'success')
    
    db.session.commit()
    flash('Profile updated successfully', 'success')
    return redirect(url_for('profile'))

@app.route('/upload_profile_picture', methods=['POST'])
@login_required
def upload_profile_picture():
    if 'profile_picture' not in request.files:
        flash('No file selected', 'danger')
        return redirect(url_for('profile'))
    
    file = request.files['profile_picture']
    if file.filename == '':
        flash('No file selected', 'danger')
        return redirect(url_for('profile'))
    
    if file and allowed_file(file.filename):
        image_data = base64.b64encode(file.read()).decode('utf-8')
        current_user.profile_picture = f"data:{file.content_type};base64,{image_data}"
        db.session.commit()
        flash('Profile picture updated successfully', 'success')
    else:
        flash('Invalid file type. Please upload JPEG, PNG or GIF.', 'danger')
    
    return redirect(url_for('profile'))

@app.route('/remove_profile_picture', methods=['POST'])
@login_required
def remove_profile_picture():
    current_user.profile_picture = None
    db.session.commit()
    flash('Profile picture removed', 'success')
    return redirect(url_for('profile'))

@app.route('/subscription')
@login_required
def subscription():
    if current_user.role == RoleEnum.SUPER_ADMIN:
        flash('Super Admin has full access to all features','info')
        return redirect(url_for('dashboard'))
    
    subscription = Subscription.query.filter_by(tenant_id=current_user.tenant_id).first()
    return render_template('subscription.html', subscription=subscription)

@app.route('/product_lookup')
@login_required
def product_lookup():
    return render_template('product_lookup.html')

@app.route('/search_customers')
@login_required
@tenant_required
def search_customers():
    q = request.args.get('q','').strip()
    if not q:
        return render_template('search_customers.html', q=q, results=[])
    
    pattern = f"%{q}%"
    results = Customer.query.filter(
        (Customer.name.ilike(pattern)) | (Customer.phone.ilike(pattern)),
        Customer.tenant_id == current_user.tenant_id
    ).order_by(Customer.name).all()
    
    return render_template('search_customers.html', q=q, results=results)

@app.route('/export/products')
@login_required
@tenant_required
def export_products():
    products = Product.query.filter_by(tenant_id=current_user.tenant_id).all()
    df = pd.DataFrame([{
        'product_id': p.product_id,
        'name': p.name,
        'price': p.price,
        'purchase_price': p.purchase_price,
        'quantity_in_stock': p.quantity_in_stock,
        'category': p.category,
        'brand': p.brand,
        'expiry_date': p.expiry_date,
        'size': p.size,
        'color': p.color
    } for p in products])
    
    buf = BytesIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    
    return send_file(buf, as_attachment=True, download_name='products.csv', mimetype='text/csv')

@app.route('/export/sales')
@login_required
@tenant_required
@subscription_required
def export_sales():
    sales = Sale.query.filter_by(tenant_id=current_user.tenant_id).all()
    rows = []
    
    for s in sales:
        for it in s.items:
            rows.append({
                'sale_id': s.sale_id,
                'date': s.sale_datetime.isoformat(),
                'customer': (s.customer.name if s.customer else ''),
                'phone': (s.customer.phone if s.customer else ''),
                'product': it.product_name,
                'qty': it.quantity_sold,
                'line_total': it.line_total
            })
    
    df = pd.DataFrame(rows)
    buf = BytesIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    
    return send_file(buf, as_attachment=True, download_name='sales.csv', mimetype='text/csv')

# ---------- START APPLICATION ----------
if __name__ == '__main__':
    ensure_files()
    
    with app.app_context():
        # Create super admin if not exists
        if User.query.filter_by(role=RoleEnum.SUPER_ADMIN).first() is None:
            super_admin = User(
                name='Super Admin', 
                email='admin@shopmanager.com', 
                role=RoleEnum.SUPER_ADMIN
            )
            super_admin.set_password('admin123')
            db.session.add(super_admin)
            db.session.commit()
            print("✅ Created super admin: admin@shopmanager.com / admin123")
    
    print("🚀 Starting ShopManager SaaS Platform...")
    print("🌐 Access at: http://localhost:5000")
    print("👑 Super Admin Login: admin@shopmanager.com / admin123")
    print("🏪 Features: Kirana, Medical, Clothing, Electronics, Mechanical Shops")
    print("📊 Complete Inventory, Sales, Customer & Payment Management")
    app.run(debug=True, host='0.0.0.0', port=5000)