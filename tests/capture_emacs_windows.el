;;; capture_emacs_windows.el --- Optional GNU Emacs geometry reference -*- lexical-binding: t; -*-
;; Run: emacs --batch -Q -l tests/capture_emacs_windows.el
;; This produces the JSON consumed by test_emacs_windows.py. No Emacs binary
;; is needed when running cpymacs' ordinary regression suite.
(require 'json)
(set-frame-parameter nil 'menu-bar-lines 0)

(defun cpymacs-reference-rectangles ()
  (vconcat
   (mapcar
    (lambda (window)
      (let ((edges (window-edges window)))
        (vector (nth 0 edges) (nth 1 edges)
                (- (nth 2 edges) (nth 0 edges))
                (- (nth 3 edges) (nth 1 edges)))))
    (window-list nil 'nomini (frame-first-window)))))

(let ((cases
       '(("same-direction-middle" 49 120
          ((split-window-right 0) (split-window-right 0) (delete-window 1)))
         ("same-direction-first" 49 120
          ((split-window-right 0) (split-window-right 0) (delete-window 0)))
         ("same-direction-last" 49 120
          ((split-window-right 0) (split-window-right 0) (delete-window 2)))
         ("stacked-middle" 49 120
          ((split-window-below 0) (split-window-below 0) (delete-window 1)))
         ("stacked-last" 49 120
          ((split-window-below 0) (split-window-below 0) (delete-window 2)))
         ("nested-mixed" 49 120
          ((split-window-right 0) (split-window-below 0)
           (split-window-right 1) (split-window-below 3)
           (delete-window 2) (delete-window 0)))
         ("recombine-horizontal" 49 120
          ((split-window-right 0) (split-window-below 0)
           (split-window-right 1) (delete-window 0) (delete-window 2)))
         ("recombine-vertical" 49 120
          ((split-window-below 0) (split-window-right 0)
           (split-window-below 1) (delete-window 0) (delete-window 2)))
         ("odd-dimensions" 24 81
          ((split-window-right 0) (split-window-below 0)
           (split-window-right 0) (delete-window 1) (delete-window 2)))
         ("eight-windows" 97 257
          ((split-window-right 0) (split-window-below 0)
           (split-window-below 2) (split-window-right 0)
           (split-window-right 2) (split-window-right 4)
           (split-window-right 6) (delete-window 4)
           (delete-other-windows 3) (split-window-below 0)))))
      (records nil))
  (dolist (case cases)
    (delete-other-windows)
    (set-frame-size (selected-frame) (nth 2 case) (nth 1 case))
    (let ((steps nil))
      (dolist (operation (nth 3 case))
        (select-window (nth (cadr operation)
                            (window-list nil 'nomini (frame-first-window))))
        (funcall (car operation))
        (push (list (cons 'command (symbol-name (car operation)))
                    (cons 'selected_pane (cadr operation))
                    (cons 'rectangles (cpymacs-reference-rectangles)))
              steps))
      (push (list (cons 'name (car case))
                  ;; In batch mode frame-width/frame-height can retain the
                  ;; initial terminal size; the root reflects actual edges.
                  (cons 'rows (1+ (window-total-height (frame-root-window))))
                  (cons 'columns (window-total-width (frame-root-window)))
                  (cons 'steps (vconcat (nreverse steps))))
            records)))
  (princ (json-encode
          (list (cons 'emacs_version emacs-version)
                (cons 'window_combination_resize window-combination-resize)
                (cons 'comparison_scope "Window rectangles at a fixed terminal size; deletion focus policy is not compared")
                (cons 'cases (vconcat (nreverse records))))))
  (terpri))
