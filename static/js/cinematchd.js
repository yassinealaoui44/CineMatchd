(() => {
    "use strict";

    const revealPosterFallback = (image) => {
        image.hidden = true;
        const fallback = image.parentElement.querySelector("[data-poster-fallback]");
        if (fallback) fallback.hidden = false;
    };

    document.querySelectorAll("[data-poster-image]").forEach((image) => {
        image.addEventListener("error", () => revealPosterFallback(image), { once: true });
        if (image.complete && image.naturalWidth === 0) revealPosterFallback(image);
    });

    const importForm = document.querySelector("[data-letterboxd-form]");

    if (importForm) {
        const zipInput = importForm.querySelector("#letterboxd-zip");
        const submitButton = importForm.querySelector("[data-import-submit]");
        const statusMessage = importForm.querySelector("[data-file-message]");
        const processingState = document.querySelector("[data-processing-state]");

        const renderState = () => {
            const file = zipInput.files && zipInput.files[0];
            let error = "";
            if (!file) error = "Choose your Letterboxd export ZIP to continue.";
            else if (!file.name.toLowerCase().endsWith(".zip")) error = "Choose the ZIP downloaded from Letterboxd. Do not extract it.";
            else if (!file.size) error = "This ZIP is empty. Download your export again.";
            else if (file.size > Number(zipInput.dataset.maxBytes)) error = "The ZIP is too large. Choose an export of 25 MiB or less.";
            zipInput.setCustomValidity(error);
            submitButton.disabled = Boolean(error);
            statusMessage.classList.toggle("is-ready", !error);
            statusMessage.textContent = error || `${file.name} — ✓ Ready to import`;
        };

        zipInput.addEventListener("change", () => {
            const previousErrors = importForm.querySelector("#upload-errors");
            if (previousErrors) previousErrors.hidden = true;
            zipInput.removeAttribute("aria-invalid");
            renderState();
        });
        // Restore the form when the browser brings this page back from its cache.
        window.addEventListener("pageshow", () => {
            importForm.hidden = false;
            processingState.hidden = true;
            renderState();
        });

        importForm.addEventListener("submit", (event) => {
            renderState();
            if (submitButton.disabled || !importForm.checkValidity()) {
                event.preventDefault();
                importForm.reportValidity();
                return;
            }
            importForm.hidden = true;
            processingState.hidden = false;
        });

        renderState();
    }

    document.querySelectorAll("[data-movie-autocomplete]").forEach((form) => {
        const input = form.querySelector("[data-autocomplete-input]");
        const selectedInput = form.querySelector("[data-autocomplete-selection]");
        const resultsBox = form.querySelector("[data-autocomplete-results]");
        const submitButton = form.querySelector("[data-autocomplete-submit]");
        const status = form.querySelector("[data-autocomplete-status]");
        const endpoint = form.dataset.searchUrl;
        const placeholderUrl = form.dataset.placeholderUrl;
        let suggestions = [];
        let activeIndex = -1;
        let debounceTimer = null;
        let requestController = null;

        const setStatus = (message, isError = false) => {
            status.textContent = message;
            status.classList.toggle("is-error", isError);
        };

        const closeMenu = () => {
            resultsBox.hidden = true;
            input.setAttribute("aria-expanded", "false");
            input.removeAttribute("aria-activedescendant");
            activeIndex = -1;
        };

        const setActive = (nextIndex) => {
            if (!suggestions.length) return;
            activeIndex = (nextIndex + suggestions.length) % suggestions.length;
            const options = Array.from(resultsBox.querySelectorAll("[role='option']"));
            options.forEach((option, index) => {
                const isActive = index === activeIndex;
                option.classList.toggle("is-active", isActive);
                option.setAttribute("aria-selected", String(isActive));
                if (isActive) {
                    input.setAttribute("aria-activedescendant", option.id);
                    option.scrollIntoView({ block: "nearest" });
                }
            });
        };

        const selectMovie = (movie) => {
            const year = movie.year ? ` (${movie.year})` : "";
            input.value = `${movie.title}${year}`;
            selectedInput.value = movie.id;
            submitButton.disabled = false;
            setStatus(`Selected ${movie.title}${year}.`);
            closeMenu();
            submitButton.focus();
        };

        const posterElement = (movie) => {
            const image = document.createElement("img");
            image.className = "autocomplete__poster";
            image.src = movie.poster_url || placeholderUrl;
            image.alt = "";
            image.loading = "lazy";
            image.width = 36;
            image.height = 54;
            if (movie.poster_url) {
                image.addEventListener("error", () => {
                    image.src = placeholderUrl;
                }, { once: true });
            }
            return image;
        };

        const renderSuggestions = (movies) => {
            resultsBox.replaceChildren();
            suggestions = movies;
            activeIndex = -1;

            if (!movies.length) {
                closeMenu();
                setStatus("No matching movies found. Try another title.", true);
                return;
            }

            movies.forEach((movie, index) => {
                const option = document.createElement("button");
                const copy = document.createElement("span");
                const title = document.createElement("b");
                const year = document.createElement("small");

                option.type = "button";
                option.id = `movie-option-${movie.id}`;
                option.className = "autocomplete__option";
                option.setAttribute("role", "option");
                option.setAttribute("aria-selected", "false");
                option.dataset.index = String(index);
                copy.className = "autocomplete__copy";
                title.textContent = movie.title;
                year.textContent = movie.year ? String(movie.year) : "Year unavailable";
                copy.append(title, year);
                option.append(posterElement(movie), copy);
                option.addEventListener("click", () => selectMovie(movie));
                option.addEventListener("mousemove", () => setActive(index));
                resultsBox.append(option);
            });

            resultsBox.hidden = false;
            input.setAttribute("aria-expanded", "true");
            setStatus(`${movies.length} matching movie${movies.length === 1 ? "" : "s"}. Choose the exact title and year.`);
        };

        const requestSuggestions = async () => {
            const query = input.value.trim();
            if (query.length < 2) {
                suggestions = [];
                closeMenu();
                setStatus("Type at least 2 characters, then choose the exact movie and year.");
                return;
            }

            if (requestController) requestController.abort();
            requestController = new AbortController();
            setStatus("Searching the CineMatchd catalog…");

            try {
                const response = await fetch(`${endpoint}?q=${encodeURIComponent(query)}`, {
                    headers: { Accept: "application/json" },
                    credentials: "same-origin",
                    signal: requestController.signal,
                });
                if (!response.ok) throw new Error("Search request failed");
                const payload = await response.json();
                renderSuggestions(Array.isArray(payload.results) ? payload.results : []);
            } catch (error) {
                if (error.name !== "AbortError") {
                    closeMenu();
                    setStatus("Movie search is unavailable right now. Please try again.", true);
                }
            }
        };

        const queueSearch = () => {
            window.clearTimeout(debounceTimer);
            debounceTimer = window.setTimeout(requestSuggestions, 180);
        };

        input.addEventListener("input", () => {
            selectedInput.value = "";
            submitButton.disabled = true;
            queueSearch();
        });

        input.addEventListener("focus", () => {
            if (input.value.trim().length >= 2 && !selectedInput.value) queueSearch();
        });

        input.addEventListener("keydown", (event) => {
            if (event.key === "ArrowDown") {
                event.preventDefault();
                if (!resultsBox.hidden) setActive(activeIndex + 1);
            } else if (event.key === "ArrowUp") {
                event.preventDefault();
                if (!resultsBox.hidden) setActive(activeIndex - 1);
            } else if (event.key === "Enter" && !resultsBox.hidden && activeIndex >= 0) {
                event.preventDefault();
                selectMovie(suggestions[activeIndex]);
            } else if (event.key === "Escape") {
                closeMenu();
            }
        });

        form.addEventListener("submit", (event) => {
            if (!selectedInput.value) {
                event.preventDefault();
                setStatus("Choose a movie from the suggestions before continuing.", true);
                input.focus();
            }
        });

        document.addEventListener("pointerdown", (event) => {
            if (!form.contains(event.target)) closeMenu();
        });

        submitButton.disabled = !selectedInput.value;
    });

    document.querySelectorAll(".message").forEach((message) => {
        window.setTimeout(() => {
            message.style.opacity = "0";
            message.style.transform = "translateY(-5px)";
            window.setTimeout(() => message.remove(), 220);
        }, 5000);
    });
})();
