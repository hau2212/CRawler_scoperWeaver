from flask import Flask, jsonify, request

app = Flask(__name__)

FEATURES = {
    "Dashboard": "dashboard",
    "Profile": "profile",
    "Products": "products",
    "Product Details": "products/1",
    "Orders": "orders",
    "Search": "search",
    "Filter": "filter",
    "Statistics": "statistics",
    "Reports": "reports",
    "Settings": "settings"
}


@app.route("/")
def index():
    buttons = "".join(
        f'<button onclick="loadData(\'{path}\')">{name}</button>'
        for name, path in FEATURES.items()
    )

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Pre-assessment Lab</title>
        <style>
            body {{
                font-family: Arial;
                padding: 40px;
                background: #f1f5f9;
            }}

            .features {{
                display: grid;
                grid-template-columns: repeat(3, 1fr);
                gap: 15px;
            }}

            button {{
                padding: 20px;
                background: white;
                border: 1px solid #94a3b8;
                border-radius: 6px;
                cursor: pointer;
            }}

            button:hover {{
                background: #e2e8f0;
            }}

            pre {{
                padding: 20px;
                background: #1e293b;
                color: white;
            }}
        </style>
    </head>

    <body>
        <h1>Pre-assessment Crawling Lab</h1>
        <p>API Discovery Test Environment</p>

        <div class="features">
            {buttons}
        </div>

        <h2>API Response</h2>

        <pre id="result">Click a feature...</pre>

        <script>
            async function loadData(path) {{
                const response = await fetch('/api/' + path);
                const data = await response.json();

                document.getElementById('result').textContent =
                    JSON.stringify(data, null, 2);
            }}
        </script>
    </body>
    </html>
    """


@app.route("/api/<path:endpoint>", methods=["GET"])
def api(endpoint):
    if endpoint not in FEATURES.values():
        return jsonify({"error": "Not found"}), 404

    return jsonify({
        "status": "success",
        "endpoint": endpoint,
        "method": request.method,
        "role_tag": request.headers.get("X-Role-Tag"),
        "account_tag": request.headers.get("X-Account-Tag"),
        "run_id": request.headers.get("X-Crawl-Run-ID")
    })


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
