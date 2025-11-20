from flask import Flask, render_template, request, url_for, session, redirect
import pandas as pd
import requests
import time
import json
import os
from dotenv import load_dotenv
from flask_session import Session
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, current_user, login_required
from flask_bcrypt import Bcrypt
from flask import flash

load_dotenv()
APP_ID = os.getenv("RAKUTEN_APP_ID") 

app = Flask(__name__)
app.secret_key = 'your-secret-key'

# Flask-Session 
app.config['SESSION_TYPE'] = 'filesystem'
app.config['SESSION_FILE_DIR'] = './flask_session_dir'
app.config['SESSION_PERMANENT'] = False

# DB設定
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///app.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

Session(app)
db = SQLAlchemy(app)
bcrypt = Bcrypt(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'



class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(128), nullable=False)

    def set_password(self, password):
        self.password_hash = bcrypt.generate_password_hash(password).decode('utf-8')

    def check_password(self, password):
        return bcrypt.check_password_hash(self.password_hash, password)


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# 買い物リストモデル
class ShoppingListItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    material = db.Column(db.String(200), nullable=False)
    recipe_title = db.Column(db.String(200))


@app.route('/', methods=['GET', 'POST'])
def index():
    cat_url = f'https://app.rakuten.co.jp/services/api/Recipe/CategoryList/20170426?format=json&applicationId={APP_ID}'
    res = requests.get(cat_url)
    data = res.json()

    # カテゴリデータ整形
    medium_map = {str(cat['categoryId']): cat for cat in data['result'].get('medium', [])}

    rows = []
    for cat in data['result'].get('large', []):
        cid = str(cat['categoryId'])
        rows.append({'category1': cid, 'category2': '', 'category3': '', 'categoryId': cid,
                     'categoryName': cat['categoryName'], 'categoryUrl': cat['categoryUrl']})

    for cat in data['result'].get('medium', []):
        cid = str(cat['categoryId'])
        parent_id = cat['parentCategoryId']
        full_id = f"{parent_id}-{cid}"
        rows.append({'category1': parent_id, 'category2': cid, 'category3': '', 'categoryId': full_id,
                     'categoryName': cat['categoryName'], 'categoryUrl': cat['categoryUrl']})

    for cat in data['result'].get('small', []):
        cid = str(cat['categoryId'])                 
        parent_id = cat['parentCategoryId']             
        grand_parent_id = medium_map.get(parent_id, {}).get('parentCategoryId', '')  
        full_id = f"{grand_parent_id}-{parent_id}-{cid}"
        rows.append({
            'category1': grand_parent_id,
            'category2': parent_id,
            'category3': cid,
            'categoryId': full_id,
            'categoryName': cat['categoryName'],
            'categoryUrl': cat['categoryUrl']
        })

    df = pd.DataFrame(rows)

    keyword = request.form.get('keyword') if request.method == 'POST' else None
    category_id = request.args.get('categoryId')  # ← URLパラメータからカテゴリIDを取得
    recipes = []
    df_keyword_html = None
    matched_categories = []

    # カテゴリ名でのキーワード検索
    if keyword:
        df_keyword = df[df['categoryName'].str.contains(keyword, na=False, case=False, regex=False)]
        df_keyword_html = df_keyword.to_html(index=False)
        matched_categories = df_keyword.to_dict(orient='records')
        category_ids = df_keyword['categoryId'].tolist()
    elif category_id:
        matched_categories = df[df['categoryId'] == category_id].to_dict(orient='records')
        category_ids = [category_id]
    else:
        category_ids = []

    if category_ids:
        all_recipes = []
        recipe_ids = set()
        MAX_REQUESTS = 10

        for i, cid in enumerate(category_ids):
            if i >= MAX_REQUESTS:
                break
            try:
                url = 'https://app.rakuten.co.jp/services/api/Recipe/CategoryRanking/20170426'
                params = {
                    'format': 'json',
                    'applicationId': APP_ID,
                    'categoryId': cid
                }
                response = requests.get(url, params=params)
                if response.status_code == 200:
                    result = response.json().get('result', [])
                    for recipe in result:
                        rid = recipe.get('recipeId')
                        if rid not in recipe_ids:
                            recipe['categoryId'] = cid
                            all_recipes.append(recipe)
                            recipe_ids.add(rid)
                time.sleep(1)
            except Exception as e:
                print(f"Error: {e}")

        if all_recipes:
            display_cols = [
                'recipeId', 'recipeTitle', 'foodImageUrl',
                'recipeUrl', 'recipeMaterial', 'recipeDescription',
                'recipeCost', 'recipeIndication', 'nickname', 'categoryId'
            ]
            recipe_df = pd.DataFrame(all_recipes)
            recipe_df = recipe_df[display_cols]

            session['recipe_df'] = recipe_df.to_json(orient='records')
            recipes = recipe_df.to_dict(orient='records')

    return render_template('index.html',
                           keyword=keyword,
                           df_keyword=df_keyword_html,
                           recipes=recipes,
                           matched_categories=matched_categories)


@app.route('/recipe/<recipe_id>')
def recipe_detail(recipe_id):
    recipe_list = json.loads(session.get('recipe_df', '[]'))
    recipe = next((r for r in recipe_list if str(r['recipeId']) == recipe_id), None)

    if not recipe:
        return "レシピが見つかりませんでした。", 404

    return render_template('recipe_detail.html', recipe=recipe, back_url=request.referrer or url_for('index'))




@app.route('/add_to_shopping_list', methods=['POST'])
def add_to_shopping_list():
    if not current_user.is_authenticated:
        # 未ログインならログインページに next パラメータ付きでリダイレクト
        # 現在のページ（リファラ）またはトップページを指定
        next_url = request.referrer or url_for('index')
        flash("ログインが必要です。")
        return redirect(url_for('login', next=next_url))

    # ログイン済みの場合、買い物リストに追加
    materials = request.form.getlist('materials')
    recipe_title = request.form.get('recipeTitle', '不明なレシピ')

    for m in materials:
        item = ShoppingListItem(user_id=current_user.id, material=m, recipe_title=recipe_title)
        db.session.add(item)
    db.session.commit()

    return redirect(url_for('shopping_list'))


@app.route('/delete_selected_items', methods=['POST'])
@login_required
def delete_selected_items():
    item_ids = request.form.getlist('item_ids')  # チェックされた item の ID のリスト

    if item_ids:
        for item_id in item_ids:
            item = ShoppingListItem.query.get(int(item_id))
            if item and item.user_id == current_user.id:
                db.session.delete(item)
        db.session.commit()

    return redirect(url_for('shopping_list'))


@app.route('/shopping_list')
@login_required
def shopping_list():
    items = ShoppingListItem.query.filter_by(user_id=current_user.id).all()
    return render_template('shopping_list.html', items=items)


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if User.query.filter_by(username=username).first():
            return 'ユーザー名がすでに使われています'
        user = User(username=username) # type: ignore
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        return redirect(url_for('login'))
    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    next_url = request.args.get('next')  # クエリパラメータから next を取得

    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)

            # POSTされたフォームに next がある場合も対応
            next_url = request.form.get('next') or next_url

            # セキュリティのため、next_url が外部リンクでないことを確認
            if next_url and next_url.startswith('/'):
                return redirect(next_url)
            return redirect(url_for('index'))

        return render_template('login.html', error='ログイン失敗', next=next_url)

    return render_template('login.html', next=next_url)



@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('index'))


if __name__ == '__main__':
    if not os.path.exists('./flask_session_dir'):
        os.mkdir('./flask_session_dir')
    with app.app_context():
        db.create_all()
    app.run(debug=True)
