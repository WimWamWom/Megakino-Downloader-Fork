import pathlib
import sys
import npyscreen
from .common import get_html_from_search, clear, get_title
from megakino.src.actions.download import download
from megakino.src.extractors.voe import voe_get_direct_link
from megakino.src.actions.syncplay import syncplay
from megakino.src.actions.watch import watch
from megakino.src.parser import args as _args


def main():
    if _args.txt:
        from megakino.src.batch import run_batch
        sys.exit(run_batch(_args.txt, _args.path, _args.parallel, _args.max_parallel, _args.report))

    HTML_CONTENTS = []
    while True:
        results = get_html_from_search()
        HTML_CONTENTS.extend(results)
        if not results:
            answer = input("No results. Search again? (y/n): ").strip().lower()
            if answer == 'y':
                continue
            if not HTML_CONTENTS:
                return
            break
        answer = input("Add additional search? (y/n): ").strip().lower()
        if answer == 'n':
            break
        elif answer == 'y':
            continue
        else:
            print("Invalid input. Please enter 'y' or 'n'.")

    episodes = {}
    for soup in HTML_CONTENTS:
        episodes.update(get_title(soup))
    titles = list(episodes.keys())

    class MegakinoForm(npyscreen.ActionForm):
        def create(self):
            self.action = self.add(npyscreen.TitleSelectOne, name="Action:", max_height=6, values=["Watch", "Download", "Syncplay"], scroll_exit=True, value=1)

            self.download_path = self.add(npyscreen.TitleFilenameCombo, name="Download Path:", value=str(_args.path))

            self.episodes = self.add(npyscreen.TitleMultiSelect, name="Choose Episodes:", values=[">>> Select all <<<"] + titles, scroll_exit=True)
            self._select_all_active = False
            self.episodes.entry_widget.when_value_edited = self._handle_select_all

        def _handle_select_all(self):
            current = list(self.episodes.value or [])
            select_all_now = 0 in current
            all_indices = list(range(len(titles) + 1))
            if select_all_now and not self._select_all_active:
                self.episodes.value = all_indices
                self._select_all_active = True
            elif not select_all_now and self._select_all_active:
                self.episodes.value = []
                self._select_all_active = False
            else:
                self._select_all_active = select_all_now
            self.episodes.display()

        def on_ok(self):
            selected_action = self.action.get_selected_objects()
            selected_episodes = self.episodes.get_selected_objects()


            all_marker = ">>> Select all <<<"
            if all_marker in selected_episodes:
                chosen_episodes = titles
            else:
                chosen_episodes = [e for e in selected_episodes if e != all_marker]
            selected_action = selected_action[0]
            selected_path = self.download_path.value or str(_args.path)
            clear()

            direct_links = []
            resolved_episodes = []
            for name in chosen_episodes:
                if not episodes[name]:
                    print(f"No VOE source for '{name}' - skipped.")
                    continue
                try:
                    direct_links.append(voe_get_direct_link(episodes[name]))
                    resolved_episodes.append(name)
                except Exception as e:
                    print(f"VOE error for '{name}': {e} - skipped.")
            chosen_episodes = resolved_episodes
            print(direct_links)
            if selected_action == "Watch":
                watch(direct_links, chosen_episodes)
            elif selected_action == "Download":
                download(direct_links, chosen_episodes, selected_path)
            elif selected_action == "Syncplay":
                syncplay(direct_links, chosen_episodes)

            self.parentApp.switchForm(None)

        def on_cancel(self):
            exit()

    class MegakinoApp(npyscreen.NPSAppManaged):
        def onStart(self):
            self.form = self.addForm("MAIN", MegakinoForm, name="Megakino-Downloader")


    app = MegakinoApp()
    app.run()


if __name__ == "__main__":
    main()
