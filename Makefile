.PHONY: install index api ui dev test oauth

install:
	pip install -r requirements.txt

index:          ## Build the RAG vector store from data/cv + data/notes
	python -m scripts.build_index

oauth:          ## One-time: get a Google Calendar refresh token
	python scripts/google_oauth_setup.py

api:            ## Run the FastAPI backend
	uvicorn api.main:app --reload --port 8000

ui:             ## Run the Streamlit UI (needs the API running)
	streamlit run ui/streamlit_app.py

dev:            ## Run API + UI together via docker compose
	docker compose up --build

test:
	pytest -q
