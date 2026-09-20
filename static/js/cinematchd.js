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
        const requiredNames = ["ratings.csv", "watched.csv", "watchlist.csv"];
        const bulkInput = importForm.querySelector("#letterboxd-files");
        const submitButton = importForm.querySelector("[data-import-submit]");
        const statusMessage = importForm.querySelector("[data-file-message]");
        const processingState = document.querySelector("[data-processing-state]");

        const renderState = () => {
            const files = Array.from(bulkInput.files || []);
            const counts = new Map();
            const errors = [];

            files.forEach((file) => {
                const name = file.name.toLowerCase();
                counts.set(name, (counts.get(name) || 0) + 1);
                if (!requiredNames.includes(name)) {
                    errors.push(`Unexpected file: ${file.name}. Choose only the three required CSV files.`);
                }
                if (file.size === 0) errors.push(`Empty file: ${file.name}. Choose a fresh Letterboxd export.`);
            });

            requiredNames.forEach((filename) => {
                const count = counts.get(filename) || 0;
                const slot = importForm.querySelector(`[data-file-slot="${filename}"]`);
                const icon = slot.querySelector("[data-slot-icon]");
                const status = slot.querySelector("[data-slot-status]");
                const isCorrect = count === 1 && files.some(
                    (file) => file.name.toLowerCase() === filename && file.size > 0
                );

                slot.classList.toggle("is-ready", isCorrect);
                icon.textContent = isCorrect ? "✓" : "○";
                status.textContent = isCorrect ? "Selected" : count > 1 ? "Duplicate" : count ? "Empty file" : "Required";
                if (count === 0) errors.push(`${filename} is still required.`);
                if (count > 1) errors.push(`Duplicate file: ${filename}. Choose exactly one of each required file.`);
            });

            const allReady = errors.length === 0;
            bulkInput.setCustomValidity(errors.join(" "));
            submitButton.disabled = !allReady;
            statusMessage.classList.toggle("is-ready", allReady);
            statusMessage.textContent = allReady
                ? "All three files are ready to import."
                : errors.join(" ");
        };

        bulkInput.addEventListener("change", renderState);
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
