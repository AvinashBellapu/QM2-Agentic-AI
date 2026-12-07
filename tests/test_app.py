import unittest
from io import StringIO
from pathlib import Path

from streamlit.testing.v1 import AppTest

from profitability import DataError, Levers, Portfolio, read_orders, seek_goal


HEADER = ("Order_ID,Order_Date,City,Category,Units,Gross_Sales_INR,Net_Sales_INR,"
          "Unit_Cost_INR,Delivery_Cost_INR,Return_Handling_Cost_INR,Returned,"
          "Customer_Rating,Actual_Delivery_Hours,Promised_Delivery_Hours,Contribution_Profit_INR\n")
FIRST = "001,2025-01-02,North,Alpha,1,100,80,30,10,0,No,5,12,16,40\n"
SECOND = "002,2025-02-01,South,Beta,2,200,150,30,20,15,Yes,,20,16,-95\n"
SAMPLE = HEADER + FIRST + SECOND
APP = Path(__file__).resolve().parents[1] / "app.py"


def run_app():
    return AppTest.from_file(str(APP), default_timeout=30).run()


def upload(app, text=SAMPLE, filename="arbitrary-name.csv"):
    return app.file_uploader[0].upload(filename, text.encode(), "text/csv").run()


def metric(app, label):
    return next(item.value for item in app.metric if item.label == label)


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.orders, self.notes = read_orders(StringIO(SAMPLE))
        self.portfolio = Portfolio.from_orders(self.orders)

    def test_reconciled_baseline(self):
        result = self.portfolio.evaluate()
        self.assertEqual((result.gross, result.discounts, result.booked, result.refunds, result.revenue),
                         (300, 70, 230, 150, 80))
        self.assertEqual((result.product, result.delivery, result.handling, result.profit), (90, 30, 15, -55))
        self.assertEqual(result.return_rate, .5)
        self.assertEqual(result.margin, -.6875)
        self.assertEqual(result, self.portfolio.evaluate(Levers()))
        self.assertIn("Differences: 0 of 2", self.notes[0])
        self.assertEqual(self.orders["On time"].mean(), .5)

    def test_interventions_interact(self):
        result = self.portfolio.evaluate(Levers(.5, .5, .1, .1))
        self.assertEqual((result.refunds, result.revenue, result.handling, result.profit), (87.5, 177.5, 7.5, 62))
        self.assertEqual(result.return_rate, .25)
        self.assertAlmostEqual(result.margin, 62 / 177.5)

    def test_goal_feasible_impossible_and_undefined(self):
        limits = Levers(.5, .5, .1, .1)
        plan, maximum = seek_goal(self.portfolio, limits, 30)
        self.assertGreaterEqual(self.portfolio.evaluate(plan).profit, 30)
        self.assertEqual(maximum, 62)
        self.assertTrue(all(getattr(plan, field) <= getattr(limits, field) for field in vars(limits)))
        self.assertIsNone(seek_goal(self.portfolio, limits, 63)[0])
        plan, maximum = seek_goal(self.portfolio, limits, .2, margin=True)
        self.assertGreaterEqual(self.portfolio.evaluate(plan).margin, .2)
        self.assertAlmostEqual(maximum, 62 / 177.5)
        self.assertEqual(seek_goal(self.portfolio, limits, -60)[0], Levers())

        returned_only = Portfolio.from_orders(self.orders.loc[self.orders.Returned])
        self.assertIsNone(returned_only.evaluate().margin)
        self.assertEqual(seek_goal(returned_only, Levers(), 0, margin=True), (None, float("-inf")))
        self.assertIsNotNone(seek_goal(returned_only, Levers(returns=1), 0, margin=True)[0])

    def test_invalid_values(self):
        for dataset, error in (
            (SAMPLE.replace("Delivery_Cost_INR", "Missing"), "Missing required columns"),
            (HEADER, "no order rows"),
            (HEADER + 'broken,line\n', "wrong number of fields"),
            (HEADER + FIRST + FIRST, "unique"),
            (SAMPLE.replace(",80,30,", ",-80,30,"), "invalid values"),
            (SAMPLE.replace(",80,30,", ",110,30,"), "exceeds Gross"),
            (SAMPLE.replace(",No,", ",Maybe,"), "Returned must"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(DataError, error):
                read_orders(StringIO(dataset))
        with self.assertRaises(ValueError):
            self.portfolio.evaluate(Levers(delivery=-.1))
        with self.assertRaises(ValueError):
            seek_goal(self.portfolio, Levers(), float("nan"))


class StreamlitTests(unittest.TestCase):
    def assert_healthy(self, app):
        self.assertEqual(len(app.exception), 0, [error.message for error in app.exception])

    def test_upload_filters_scenarios_and_goal(self):
        app = run_app()
        self.assert_healthy(app)
        self.assertEqual(len(app.metric), 0)
        upload(app)
        self.assert_healthy(app)
        self.assertEqual(metric(app, "Contribution profit"), "−₹55.00")
        self.assertEqual(metric(app, "Scenario contribution"), "−₹55.00")
        self.assertTrue(any("Management Insights" == item.value for item in app.subheader))

        app.slider(key="plan_returns").set_value(50).run()
        self.assert_healthy(app)
        self.assertEqual(metric(app, "Scenario contribution"), "₹27.50")
        app.number_input(key="goal_profit_target").set_value(1_000).run()
        self.assertTrue(any("unattainable" in item.value for item in app.warning))
        app.number_input(key="goal_profit_target").set_value(-10).run()
        self.assertTrue(any("Feasible plan" in item.value for item in app.success))

        app.multiselect(key="filter_City").set_value(["North"]).run()
        self.assert_healthy(app)
        self.assertEqual(metric(app, "Contribution profit"), "₹40.00")
        app.selectbox(key="filter_returns").set_value("Returned orders").run()
        self.assertTrue(any("No orders match" in item.value for item in app.warning))

    def test_sessions_replacement_removal_and_validation(self):
        original = upload(run_app())
        modified = SAMPLE.replace("North", "New City").replace(",80,30,", ",95,30,")
        other = upload(run_app(), modified, "different-export.csv")
        self.assert_healthy(other)
        self.assertEqual(metric(original, "Contribution profit"), "−₹55.00")
        self.assertEqual(metric(other, "Contribution profit"), "−₹40.00")
        self.assertIn("New City", other.multiselect(key="filter_City").options)
        self.assertNotIn("New City", original.multiselect(key="filter_City").options)
        original.multiselect(key="filter_City").set_value(["North"]).run()
        original.slider(key="plan_returns").set_value(50).run()
        original.file_uploader[0].set_value(("replacement.csv", modified.encode(), "text/csv")).run()
        self.assert_healthy(original)
        self.assertEqual(original.multiselect(key="filter_City").value, [])
        self.assertEqual(original.slider(key="plan_returns").value, 0)
        self.assertEqual(metric(original, "Contribution profit"), "−₹40.00")
        original.file_uploader[0].clear().run()
        self.assertEqual(len(original.metric), 0)
        self.assertEqual(metric(other, "Contribution profit"), "−₹40.00")
        invalid = SAMPLE.replace("Delivery_Cost_INR", "Missing")
        upload(original, invalid)
        self.assert_healthy(original)
        self.assertIn("Missing required columns: Delivery_Cost_INR", original.error[0].value)


if __name__ == "__main__":
    unittest.main()
