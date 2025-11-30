# app.py
from flask import (
    Flask,
    render_template,
    request,
    session,
    send_file,
    redirect,
    url_for,
)
from datetime import datetime

from service.converter import convert


app = Flask(__name__)
# magyar komment: session miatt kell – prod-ban normális random kulcs legyen
app.secret_key = "dev-secret-change-me"


@app.route("/", methods=["GET"])
def index():
    current_year = datetime.now().year
    return render_template("index.html", year=current_year)


@app.route("/convert", methods=["POST"])
def converter():
    file = request.files.get("csv_file")
    if not file:
        return "Nem kaptam CSV fájlt.", 400

    try:
        result = convert(file, request.form)
    except ValueError as e:
        return str(e), 400

    session["cleaned_path"] = result.get("output_path")
    session["cleaned_name"] = result.get("output_name", "cleaned.csv")

    context = {
        "result": {
            "file_name": result["file_name"],
            "rows_count": len(result["rows"]),
            "cleaned_count": len(result["cleaned_rows"]),
            "cols_count": len(result["header"]),
            "options": result["options"],
            "plan": result["plan"],
            "platform": result["shop_type"],
            "messages": result["messages"],
        },
        "year": datetime.now().year,
    }

    return render_template("convert.html", **context)


@app.route("/download-cleaned", methods=["GET"])
def download_cleaned():
    cleaned_path = session.get("cleaned_path")
    cleaned_name = session.get("cleaned_name", "cleaned.csv")

    # ha valaki csak úgy beírja az URL-t, ne robbanjon
    if not cleaned_path:
        return redirect(url_for("index"))

    return send_file(
        cleaned_path,
        mimetype="text/csv",
        as_attachment=True,
        download_name=cleaned_name,
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=True)
