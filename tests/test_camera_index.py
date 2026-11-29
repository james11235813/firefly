from sonicfire.devices.camera import backend_index

# Real orders seen on the bench laptop: DirectShow and Media Foundation number the same cameras differently.
DS = ["UGREEN Camera 4K", "USB Camera", "Integrated Webcam"]
MS = ["Integrated Webcam", "UGREEN Camera 4K", "USB Camera"]


def test_same_camera_gets_its_own_index_per_backend():
    assert backend_index("0:UGREEN Camera 4K", "dshow", DS, MS) == 0
    assert backend_index("0:UGREEN Camera 4K", "msmf", DS, MS) == 1
    assert backend_index("1:USB Camera", "msmf", DS, MS) == 2
    assert backend_index("2:Integrated Webcam", "msmf", DS, MS) == 0


def test_saved_index_that_moved_is_found_by_name():
    # saved before the UGREEN camera was plugged in, when the webcam was DirectShow index 1
    assert backend_index("1:Integrated Webcam", "dshow", DS, MS) == 2
    assert backend_index("1:Integrated Webcam", "msmf", DS, MS) == 0


def test_same_name_cameras_keep_their_order():
    ds = ["USB Camera", "Webcam", "USB Camera"]
    ms = ["Webcam", "USB Camera", "USB Camera"]
    assert backend_index("0:USB Camera", "msmf", ds, ms) == 1
    assert backend_index("2:USB Camera", "msmf", ds, ms) == 2


def test_unknown_name_or_missing_msmf_list_falls_back():
    assert backend_index("3:Gone camera", "msmf", DS, MS) == 3
    assert backend_index("0:UGREEN Camera 4K", "msmf", DS, []) == 0
    assert backend_index("2", "dshow", DS, MS) == 2
