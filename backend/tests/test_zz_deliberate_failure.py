"""ВРЕМЕННО: заведомо падающий тест для проверки аннотаций в Actions (ветка debug/ci-annotations-check, в main не вливается)."""


def test_deliberately_failing_for_annotation_check():
    assert "аннотация, должна быть видна" == "через API проверки"
