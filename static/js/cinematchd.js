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
        const inputs = new Map(
            Array.from(importForm.querySelectorAll("[data-required-upload]"))
                .map((input) => [input.dataset.requiredUpload, input])
        );
        const bulkInput = document.querySelector("[data-bulk-file-input]");
        const dropZone = document.querySelector("[data-drop-zone]");
        const submitButton = importForm.querySelector("[data-import-submit]");
        const statusMessage = importForm.querySelector("[data-file-message]");
        const processingState = document.querySelector("[data-processing-state]");
        let rejectedNames = [];

        const setInputFile = (input, file) => {
            const transfer = new DataTransfer();
            transfer.items.add(file);
            input.files = transfer.files;
        };

        const selectedFile = (input) => (
            input && input.files && input.files.length ? input.files[0] : null
        );

        const renderState = () => {
            let readyCount = 0;

            requiredNames.forEach((filename) => {
                const input = inputs.get(filename);
                const slot = importForm.querySelector(`[data-file-slot="${filename}"]`);
                const icon = slot.querySelector("[data-slot-icon]");
                const status = slot.querySelector("[data-slot-status]");
                const file = selectedFile(input);
                const isCorrect = Boolean(file && file.name.toLowerCase() === filename);

                slot.classList.toggle("is-ready", isCorrect);
                icon.textContent = isCorrect ? "✓" : "○";
                status.textContent = isCorrect ? "Selected" : "Required";

                if (file && !isCorrect) {
                    input.setCustomValidity(`Choose the file named ${filename}.`);
                    status.textContent = `Wrong file: ${file.name}`;
                } else {
                    input.setCustomValidity("");
                }

                if (isCorrect) readyCount += 1;
            });

            const missingCount = requiredNames.length - readyCount;
            const allReady = missingCount === 0;
            submitButton.disabled = !allReady;
            statusMessage.classList.toggle("is-ready", allReady);
            if (allReady) {
                statusMessage.textContent = "All three files are ready to import.";
            } else if (rejectedNames.length) {
                statusMessage.textContent =
                    `Ignored ${rejectedNames.join(", ")}. Choose only ratings.csv, watched.csv, and watchlist.csv.`;
            } else {
                statusMessage.textContent =
                    `${missingCount} required file${missingCount === 1 ? "" : "s"} still missing.`;
            }
        };

        const addFiles = (fileList) => {
            rejectedNames = [];
            Array.from(fileList).forEach((file) => {
                const expectedName = file.name.toLowerCase();
                const input = inputs.get(expectedName);
                if (input && expectedName.endsWith(".csv")) {
                    setInputFile(input, file);
                } else {
                    rejectedNames.push(file.name);
                }
            });
            renderState();
        };

        inputs.forEach((input) => input.addEventListener("change", () => {
            rejectedNames = [];
            renderState();
        }));
        bulkInput.addEventListener("change", () => addFiles(bulkInput.files));

        dropZone.addEventListener("click", () => bulkInput.click());
        dropZone.addEventListener("keydown", (event) => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                bulkInput.click();
            }
        });

        ["dragenter", "dragover"].forEach((eventName) => {
            dropZone.addEventListener(eventName, (event) => {
                event.preventDefault();
                dropZone.classList.add("is-dragging");
            });
        });
        ["dragleave", "drop"].forEach((eventName) => {
            dropZone.addEventListener(eventName, (event) => {
                event.preventDefault();
                dropZone.classList.remove("is-dragging");
            });
        });
        dropZone.addEventListener("drop", (event) => {
            if (event.dataTransfer) addFiles(event.dataTransfer.files);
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
