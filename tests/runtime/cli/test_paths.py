
import pytest

from tests.runtime.cli.loader import load

cli = load()


@pytest.fixture
def root(tmp_path):
    projects = tmp_path / "opt" / "projects"
    projects.mkdir(parents=True)
    return projects


def test_a_folder_and_its_subfolders_belong_to_the_project(root):
    (root / "blog" / "src" / "pages").mkdir(parents=True)
    expected = (root / "blog").resolve()
    assert cli.project_of(root / "blog", root) == expected
    assert cli.project_of(root / "blog" / "src" / "pages", root) == expected


def test_the_home_symlink_reaches_the_same_project(root, tmp_path):
    (root / "blog").mkdir()
    link = tmp_path / "home" / "projects"
    link.parent.mkdir()
    link.symlink_to(root)
    assert cli.project_of(link / "blog", root) == (root / "blog").resolve()


def test_the_projects_root_itself_and_folders_outside_it_are_no_project(root, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    assert cli.project_of(root, root) is None
    assert cli.project_of(tmp_path / "elsewhere", root) is None


def test_a_folder_whose_name_is_not_an_id_must_be_renamed_first(root):
    folder = root / "My Blog"
    folder.mkdir()
    with pytest.raises(cli.EggieError, match="'my-blog'"):
        cli.require_id(folder)


def test_a_folder_name_with_nothing_usable_is_refused(root):
    folder = root / "???"
    folder.mkdir()
    with pytest.raises(cli.EggieError, match="cannot be a project name"):
        cli.require_id(folder)
