from services.objectives import find_general_objective


def test_a_goal_broken_over_lines_is_read_whole():
    text = ("1.0 INTRODUCTION\n"
            "By incorporating this method, the study aims to offer insights into the ESG priorities of Cebu-\n"
            "based corporate investors, which can find relevant guidance for sustainability investment\n"
            "strategies.")
    found = find_general_objective([{"name": "introduction", "text": text}])
    assert found["sentence"] == ("By incorporating this method, the study aims to offer insights into the ESG priorities of "
                                 "Cebu-based corporate investors, which can find relevant guidance for sustainability investment strategies.")
