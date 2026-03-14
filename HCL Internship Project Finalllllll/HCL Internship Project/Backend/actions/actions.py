# This files contains your custom actions which can be used to run
# custom Python code.
#
# See this guide on how to implement these action:
# https://rasa.com/docs/rasa/custom-actions


# This is a simple example for a custom action which utters "Hello World!"

# from typing import Any, Text, Dict, List
#
# from rasa_sdk import Action, Tracker
# from rasa_sdk.executor import CollectingDispatcher
#
#
# class ActionHelloWorld(Action):
#
#     def name(self) -> Text:
#         return "action_hello_world"
#
#     def run(self, dispatcher: CollectingDispatcher,
#             tracker: Tracker,
#             domain: Dict[Text, Any]) -> List[Dict[Text, Any]]:
#
#         dispatcher.utter_message(text="Hello World!")
#
#         return []
# actions/actions.py
# actions/actions.py
# actions/actions.py
from rasa_sdk import Action, Tracker
from rasa_sdk.executor import CollectingDispatcher
import pymysql
from typing import Any, Text, Dict, List
import google.generativeai as genai
import pandas as pd
import nltk
import os
from nltk.tokenize import word_tokenize
from nltk.corpus import stopwords
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# NLTK setup
nltk.download("punkt")
nltk.download("stopwords")
stop_words = set(stopwords.words("english"))


# Configure Gemini
genai.configure(api_key="AIzaSyCiu1Obb2OCP9jROl1_zT9X7nyp5tvVkhg")

# ======== TEXT PREPROCESSOR ========
def preprocess(text):
    tokens = word_tokenize(str(text).lower())
    tokens = [w for w in tokens if w.isalnum() and w not in stop_words]
    return " ".join(tokens)


DEPT_SYNONYMS = {
    "computer science and engineering": ["cse", "computer science", "cs", "comp sci"],
    "electronics and communication engineering": ["ece", "electronics", "communication"],
    "electrical and electronics engineering": ["eee", "electrical", "electronics"],
    "mechanical engineering": ["mech", "mechanical"],
    "civil engineering": ["civil"],
    "information technology": ["it", "info tech", "information tech"],
    "biomedical engineering": ["bme", "biomedical"],
    "chemical engineering": ["chemical"]
}

CATEGORY_SYNONYMS = {
    "faculty": ["staff", "teacher", "professor", "lecturer", "hod"],
    "exam": ["test", "examination", "assessment", "schedule"],
    "events": ["function", "fest", "celebration", "program"],
    "library": ["books", "novel", "textbook"],
    "holidays": ["vacation", "day off"],
    "hostel": ["dorm", "accommodation"],
    "mess_timings": ["food timings", "canteen hours", "meal times"]
}

# ======== SYNONYM MAP FOR CATEGORIES ========
BOOK_SYNONYMS = {
    "mathematics": ["math", "maths", "mathematics", "algebra", "geometry", "calculus"],
    "computer science": ["computer science", "cse", "comp sci", "computers", "cs"],
    "artificial intelligence": ["ai", "artificial intelligence", "machine learning", "ml"],
    "programming": ["programming", "coding", "software development", "dev", "python", "java", "c++"],
    "literature": ["literature", "novel", "poetry", "fiction", "stories"],
    "history": ["history", "historical", "ancient", "modern history"],
    "science": ["science", "physics", "chemistry", "biology", "natural science"]
}

from difflib import get_close_matches


def detect_book_category(query: str) -> str:
    """
    Detect book category ONLY using BOOK_SYNONYMS.
    Returns canonical category name (e.g., 'mathematics') if match found,
    otherwise None.
    """
    q = query.lower()

    # Direct match in synonyms
    for cat, syns in BOOK_SYNONYMS.items():
        if cat in q or any(s in q for s in syns):
            return cat

    # Fuzzy matching as last fallback
    all_keywords = [cat for cat in BOOK_SYNONYMS] + sum(BOOK_SYNONYMS.values(), [])
    match = get_close_matches(q, all_keywords, n=1, cutoff=0.7)
    if match:
        # Find which category that keyword belongs to
        for cat, syns in BOOK_SYNONYMS.items():
            if match[0] == cat or match[0] in syns:
                return cat

    return None


def load_library_df():
    """
    Load and normalize library.csv
    - Ensures required columns exist
    - Normalizes category into canonical BOOK_SYNONYMS categories
    - Normalizes status into {available, borrowed}
    """
    csv_path = os.path.join(os.path.dirname(__file__), "library.csv")
    df = pd.read_csv(csv_path, encoding="utf-8-sig", dtype=str, keep_default_na=False)

    df.columns = [c.strip().lower() for c in df.columns]

    required_cols = ["title", "author", "category", "status"]
    for col in required_cols:
        if col not in df.columns:
            raise ValueError(f"Missing column in library.csv: {col}")

    # Strip whitespace
    for col in required_cols:
        df[col] = df[col].astype(str).str.strip()

    # Normalize category using BOOK_SYNONYMS
    def canon_category(cat: str) -> str:
        c = cat.lower().strip()
        for k, syns in BOOK_SYNONYMS.items():
            if c == k or c in syns:
                return k
        return c  # fallback: keep as is if not in synonyms

    df["category_norm"] = df["category"].apply(canon_category)

    # Normalize status
    df["status_norm"] = df["status"].str.lower().map({
        "available": "available",
        "yes": "available",
        "borrowed": "borrowed",
        "checked out": "borrowed",
        "unavailable": "borrowed",
        "no": "borrowed"
    }).fillna(df["status"].str.lower())

    return df


# Initialize library dataframe once
library_df = load_library_df()



# ======== BUILD BOOK VECTOR STORE ========
def build_book_vector_store():
    book_entries = []

    for _, row in library_df.iterrows():
        raw_category = str(row['category']).strip().lower()
        title = str(row['title']).strip().lower()
        author = str(row['author']).strip().lower()
        status = str(row['status']).strip().lower()

        # Normalize category and find synonyms
        matched_category = raw_category
        keywords = []

        for key_cat, syns in BOOK_SYNONYMS.items():
            if raw_category == key_cat or raw_category in syns:
                matched_category = key_cat
                keywords = syns
                break

        keyword_text = " ".join(keywords)

        # Expanded book entry text for better matching
        entry_text = f"{title} {author} {matched_category} {keyword_text} status:{status}"
        book_entries.append(
            (entry_text, f"{row['title']} by {row['author']} ({row['category']}) is {row['status']}")
        )

    # Vectorize books
    book_texts = [preprocess(text) for text, _ in book_entries]
    book_vectorizer = TfidfVectorizer()
    book_vectors = book_vectorizer.fit_transform(book_texts)

    return book_entries, book_vectorizer, book_vectors



# ======== BUILD KNOWLEDGE BASE ========
def build_vector_store():
    data_entries = []

    try:
        connection = pymysql.connect(
            host="localhost",
            user="root",
            password="",
            database="college_db",
            port=3306
        )
        cursor = connection.cursor()

        # 1. Locations
        cursor.execute("SELECT name, description, building, floor FROM locations")
        for name, desc, building, floor in cursor.fetchall():
            keywords = "location place where situated address campus"
            entry_text = f"{name} {keywords} building {building} floor {floor} {desc}"
            data_entries.append((entry_text, f"{name} is located in Building {building}, Floor {floor}. {desc}"))

        # 2. Timings
        cursor.execute("SELECT type, time FROM timings")
        for t, time in cursor.fetchall():
            keywords = "timings hours schedule open close when"
            entry_text = f"{t} {keywords} {time}"
            data_entries.append((entry_text, f"{t} timings are {time}"))

        # 3. Courses
        cursor.execute("""SELECT d.name, c.name FROM course c 
                   JOIN department d ON c.department_id = d.dept_id""")
        for dept, course in cursor.fetchall():
            dept_lower = dept.lower()
            synonyms = DEPT_SYNONYMS.get(dept_lower, [])
            # Generate possible short forms like CSE for Computer Science
            short_form = ''.join([word[0] for word in dept.split() if word[0].isalpha()]).upper()
            entry_text = (
                f"{course} course subject syllabus paper branch stream "
                f"in {dept_lower} {short_form} {' '.join(synonyms)}"
            )
            data_entries.append((entry_text, f"Course {course} in Department {dept}"))
        # 4. Staff
        cursor.execute("""SELECT s.name, s.designation, d.name FROM staff s 
                          JOIN department d ON s.department_id = d.dept_id""")
        for name, desig, dept in cursor.fetchall():
            dept_lower = dept.lower()
            dept_syns = DEPT_SYNONYMS.get(dept_lower, [])
            cat_syns = CATEGORY_SYNONYMS.get("faculty", [])
            entry_text = f"{name} {desig} faculty staff {' '.join(cat_syns)} {dept_lower} {' '.join(dept_syns)}"
            data_entries.append((entry_text, f"{name} ({desig}) in {dept} department"))

        # 5. Exams
        cursor.execute("SELECT subject_name, date, time FROM exam")
        for sub, date, time in cursor.fetchall():
            syns = CATEGORY_SYNONYMS.get("exam", [])
            entry_text = f"exam test {sub} {' '.join(syns)} {date} {time}"
            data_entries.append((entry_text, f"Exam for {sub} is on {date} at {time}"))

        # 6. Hostel
        cursor.execute("SELECT name, description, floor, capacity FROM hostels")
        for name, desc, floor, cap in cursor.fetchall():
            syns = CATEGORY_SYNONYMS.get("hostel", [])
            entry_text = f"{name} hostel dorm accommodation {' '.join(syns)} floor {floor} capacity {cap} {desc}"
            data_entries.append((entry_text, f"{name} hostel on floor {floor} capacity {cap}: {desc}"))

        # 7. Hostel Menu
        cursor.execute("SELECT day_of_week, breakfast, lunch, dinner FROM weekly_hostel_menu")
        for day, b, l, d in cursor.fetchall():
            entry_text = f"{day} hostel menu food breakfast {b} lunch {l} dinner {d}"
            data_entries.append((entry_text, f"{day} menu: Breakfast {b}, Lunch {l}, Dinner {d}"))

        # 8. Mess Timings
        cursor.execute("SELECT type, time FROM timings WHERE type IN ('Breakfast', 'Lunch', 'Dinner', 'Snacks')")
        for t, time in cursor.fetchall():
            syns = CATEGORY_SYNONYMS.get("mess_timings", [])
            entry_text = f"{t} mess meal canteen {' '.join(syns)} time {time}"
            data_entries.append((entry_text, f"{t} time is {time}"))

        # 9. Holidays
        cursor.execute("SELECT name, date, description FROM holidays")
        for name, date, desc in cursor.fetchall():
            syns = CATEGORY_SYNONYMS.get("holidays", [])
            entry_text = f"holiday vacation {' '.join(syns)} {name} {date} {desc}"
            data_entries.append((entry_text, f"Holiday: {name} on {date}. {desc}"))

        # 10. Events
        cursor.execute("SELECT event_name, description, location, date, time, organizer FROM events")
        for ename, desc, loc, date, time, org in cursor.fetchall():
            syns = CATEGORY_SYNONYMS.get("events", [])
            entry_text = f"event function fest celebration program {' '.join(syns)} {ename} {date} {time} {loc} {desc} {org}"
            data_entries.append((entry_text, f"Event {ename} on {date} at {time} in {loc}. {desc} (Organized by {org})"))

        # 11. Departments
        cursor.execute("SELECT name FROM department")
        for (name,) in cursor.fetchall():
            syns = DEPT_SYNONYMS.get(name.lower(), [])
            entry_text = f"department {name} {' '.join(syns)}"
            data_entries.append((entry_text, f"Department: {name}"))

        # 12. Library books
        for _, row in library_df.iterrows():
            syns = CATEGORY_SYNONYMS.get("library", [])
            entry_text = f"{row['title']} {row['author']} {row['category']} {' '.join(syns)} status:{row['status']}"
            data_entries.append((entry_text, f"{row['title']} by {row['author']} ({row['category']}) is {row['status']}"))

    finally:
        if 'connection' in locals():
            connection.close()

    # Preprocess text for vectorization
    texts = [preprocess(text) for text, _ in data_entries]
    vectorizer = TfidfVectorizer()
    vectors = vectorizer.fit_transform(texts)

    return data_entries, vectorizer, vectors

# Build at startup
DATA_ENTRIES, VECTORIZER, VECTORS = build_vector_store()
BOOK_ENTRIES, BOOK_VECTORIZER, BOOK_VECTORS = build_book_vector_store()


# ======== ACTION CLASS ========
class ActionGeminiEnhancer(Action):
    def name(self) -> Text:
        return "action_gemini_enhancer"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: Dict[Text, Any]) -> List[Dict[Text, Any]]:

        user_message = tracker.latest_message.get('text')
        processed_query = preprocess(user_message)
        library_keywords = ["book", "books", "library", "novel", "textbook", "reading hall"]
        # Keywords that clearly mean it's NOT a library query
        non_library_keywords = ["course", "courses", "exam", "faculty", "staff", "event", "hostel", "department", "menu", "holiday"]
        q_lower = user_message.lower()
        
        # If the question is about books/library → search only in BOOK_ENTRIES
        if any(word in q_lower for word in library_keywords):
            q = user_message.lower()

            # ✅ Smarter category detection (from both BOOK_SYNONYMS + DEPT_SYNONYMS)
            cat = detect_book_category(q)
            if not cat:
                for dept, syns in DEPT_SYNONYMS.items():
                    if dept in q or any(s in q for s in syns):
                        cat = dept
                        break

            # ✅ Detect availability
            status = None
            if "available" in q or "in stock" in q:
                status = "available"
            elif "borrowed" in q or "checked out" in q or "issued" in q:
                status = "borrowed"

            # ✅ Filter directly from CSV
            df = library_df.copy()
            if cat:
                df = df[df["category_norm"].str.contains(cat, case=False, na=False)]
            if status:
                df = df[df["status_norm"] == status]

            if not df.empty:
                # If more than 5 books, just give list not full sentences
                if len(df) > 5:
                    results = [f"- {row['title']} by {row['author']}" for _, row in df.iterrows()]
                else:
                    results = [
                        f"{row['title']} by {row['author']} ({row['category']}) is {row['status']}"
                        for _, row in df.iterrows()
                    ]
            else:
                # ✅ Fallback vector search inside BOOK_ENTRIES only
                query_vector = BOOK_VECTORIZER.transform([processed_query])
                similarities = cosine_similarity(query_vector, BOOK_VECTORS).flatten()
                top_indices = similarities.argsort()[-5:][::-1]
                results = [BOOK_ENTRIES[i][1] for i in top_indices if similarities[i] > 0.05]

            # Make sure we don't fall into general search after library
            if not results:
                results = ["No matching books found in the library."]
            raw_info = "\n".join(results)

        import pymysql

        course_keywords = ["course", "courses", "subjects", "syllabus"]

        if any(word in q_lower for word in course_keywords):
            try:
                connection = pymysql.connect(
                    host="localhost",
                    user="root",
                    password="",
                    database="college_db",
                    port=3306
                )
                cursor = connection.cursor()
                cursor.execute("""SELECT c.name, d.name 
                                FROM course c
                                JOIN department d ON c.department_id = d.dept_id""")
                course_list = [f"{c} ({d})" for c, d in cursor.fetchall()]
                if course_list:
                    results = [", ".join(course_list)]
                else:
                    results = ["No courses found."]
            except Exception as e:
                results = [f"Error fetching courses: {e}"]
            finally:
                if 'connection' in locals():
                    connection.close()


        else:
            # General search
            # Expand query with synonyms for better matching
            expanded_query = user_message.lower()
            for key, syns in {**CATEGORY_SYNONYMS, **DEPT_SYNONYMS}.items():
                if key in expanded_query:
                    expanded_query += " " + " ".join(syns)

            processed_query = preprocess(expanded_query)
            
            query_vector = VECTORIZER.transform([processed_query])
            similarities = cosine_similarity(query_vector, VECTORS).flatten()

            top_indices = similarities.argsort()[-5:][::-1]
            results = [DATA_ENTRIES[i][0] for i in top_indices if similarities[i] > 0.1]


        if results:
            raw_info = "\n".join(results)
        else:
            raw_info = "Sorry, I could not find relevant information."

        # Format via Gemini
        # Gemini Response with question + data
        prompt = f"""
        You are a helpful college assistant chatbot.

        Question: {user_message}

        Relevant data from the database:
        {raw_info}

        Instructions:
        - Use ONLY the relevant data to answer the question.
        - Do not add unrelated information.
        - Keep the answer concise but clear.
        - If no exact match exists, say that politely and say to ask admin for that query.
        """

        model = genai.GenerativeModel("gemini-1.5-flash")
        response = model.generate_content(prompt)
        dispatcher.utter_message(text=response.text)

        return []
