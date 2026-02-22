#! python3

import os
import requests
import sys
import sqlite3
import argparse
from datetime import datetime
from tabulate import tabulate

DATE_FMT = "%Y-%m-%dT%H:%M:%S%z"

# Initial url for the the consumption data, with the start and end period provided
def get_initial_url(start_period, end_period):
    return f"https://api.octopus.energy/v1/electricity-meter-points/3200000850091/meters/24J0675064/consumption/?period_from={start_period}&period_to={end_period}"

# Read and return the API key
def read_api_key():
    # Get the path to the API key file
    api_key_path = os.path.expanduser('~/Documents/octopus.key')

    try:
        # Open the file and read the API key
        with open(api_key_path, 'r') as file:
            api_key = file.read().strip()
    except FileNotFoundError:
        print(f"Error: The file {api_key_path} does not exist.")
    except Exception as e:
        print(f"An error occurred: {e}")

    return api_key

def read_url(url, api_key):
    response = requests.get(url, auth=(api_key, ""))
    # Check if the request was successful
    if response.status_code != 200:
        print(f"Error: Received status code {response.status_code} for URL: {url}")
        raise Exception(f"Failed to fetch data from {url}")

    return response.json()

# Check if the start of the 30-minute period is within the off peak hours (23:30 to 05:30)
def off_peak(start_time):
    # Convert the string to a datetime object
    time = datetime.strptime(start_time, DATE_FMT)
    hour = time.hour
    minute = time.minute

    return (hour == 23 and minute >= 30) or (hour >= 0 and hour < 5) or (hour == 5 and minute <= 30)

# Create a class storing the off-peak and peak comsumption data for a day
class DailyConsumption:
    def __init__(self, date):
        self.date = date
        self.peak_consumption = 0

    def add_consumption(self, start_time, consumption):
        if not off_peak(start_time):
            # If it is higher than 3.5 kWh, then we have the car charging. Substract it
            if consumption > 3.5:
                self.peak_consumption += consumption - 3.5
            elif consumption > 0.01:
                self.peak_consumption += consumption

class Summary:
    def __init__(self, num_bats=0):
        self.daily_consumptions = {}
        self.num_bats = num_bats

    def add_consumption(self, start_time, consumption):
        date = start_time.split('T')[0]
        if date not in self.daily_consumptions:
            self.daily_consumptions[date] = DailyConsumption(date)

        self.daily_consumptions[date].add_consumption(start_time, consumption)

    def print_summary(self):
        print("Daily Peak Consumption")
        table_data = []
        consumptions = []
        shifted_consumptions = []
        unshifted_consumptions = []
        spare_consumptions = []
        total = 0
        shifted_total = 0
        unshifted_total = 0
        spare_total = 0
        for date, daily_consumption in self.daily_consumptions.items():
            if daily_consumption.peak_consumption > 0:
                if daily_consumption.peak_consumption <= 11 * self.num_bats:
                    shifted_load = daily_consumption.peak_consumption
                    unshifted_load = 0
                    spare_load = 11 * self.num_bats - shifted_load
                else:
                    shifted_load = 11 * self.num_bats
                    unshifted_load = daily_consumption.peak_consumption - shifted_load
                    spare_load = 0
                table_data.append([date, f"{daily_consumption.peak_consumption:.2f}", f"{shifted_load:.2f}", f"{unshifted_load:.2f}", f"{spare_load:.2f}"])
                spare_consumptions.append(spare_load)
                spare_total += spare_load
                consumptions.append(daily_consumption.peak_consumption)
                total += daily_consumption.peak_consumption
                shifted_consumptions.append(shifted_load)
                shifted_total += shifted_load
                unshifted_consumptions.append(unshifted_load)
                unshifted_total += unshifted_load

        print(tabulate(table_data, headers=["Date", "Peak Consumption (kWh)", "Shifted Load (kWh)", "Unshifted Load (kWh)", "Spare Capacity (kWh)"], tablefmt="grid"))

        if consumptions:
            consumptions.sort()
            mean = total / len(consumptions)
            summary_data = [
                ["Highest", f"{max(consumptions):.2f} kWh"],
                ["Lowest", f"{min(consumptions):.2f} kWh"],
                ["Mean", f"{mean:.2f} kWh"],
                ["Total", f"{total:.2f} kWh"],
                ["Cost (£0.29/kWh)", f"£{total * 0.29:.2f}"],
                ["Savings (£0.07/kWh)", f"£{total * (0.29 - 0.07):.2f}"],
                [f"Predicted Savings with {self.num_bats} batteries", f"£{shifted_total * (0.29 - 0.07):.2f}"],
                [f"Unshifted Cost with {self.num_bats} batteries", f"£{unshifted_total * 0.29:.2f}"],
                [f"Estimate Export Savings with {self.num_bats} batteries", f"£{spare_total * 0.12:.2f}"],
                [f"Predicted Total Cost with {self.num_bats} batteries", f"£{(shifted_total * 0.07) + (unshifted_total * 0.29) - (spare_total * 0.12):.2f}"],
                [f"Total Savings with {self.num_bats} batteries", f"£{(shifted_total * (0.29 - 0.07)) + (spare_total * 0.12):.2f}"]
            ]
            print("\nSummary:")
            print(tabulate(summary_data, headers=["Metric", "Value"], tablefmt="grid"))

def main():
    parser = argparse.ArgumentParser(description="Fetch and analyze Octopus energy consumption data.")
    parser.add_argument('--start_period', type=str, help='Start period in ISO format (YYYY-MM-DDTHH:MM:SS+ZZZZ). If not provided and data exists in DB, uses the last interval_end from DB.')
    parser.add_argument('--end_period', type=str, help='End period in ISO format (YYYY-MM-DDTHH:MM:SS+ZZZZ). Defaults to current time if not provided.')
    parser.add_argument('--num_bats', type=int, default=0)

    args = parser.parse_args()

    summary = Summary(args.num_bats)

    api_key = read_api_key()

    # Create SQLite database and table
    conn = sqlite3.connect('consumption.db')
    cursor = conn.cursor()
    cursor.execute('''CREATE TABLE IF NOT EXISTS consumption (
        start_time TEXT PRIMARY KEY,
        interval_end TEXT,
        consumption REAL
    )''')

    # Determine start and end periods
    cursor.execute('SELECT start_time FROM consumption ORDER BY start_time ASC LIMIT 1')
    result = cursor.fetchone()

    if result:
        default_start = result[0]
    else:
        default_start = None

    start_period = args.start_period if args.start_period else default_start
    if start_period is None:
        print("Error: No start period provided and no data in database. Please specify --start_period.")
        sys.exit(1)

    # Round down the current time to the nearest half hour
    dt = datetime.now()
    dt = dt.replace(minute=(dt.minute // 30) * 30, second=0, microsecond=0)
    end_period = args.end_period if args.end_period else dt.strftime(DATE_FMT)

    # Get the interval_end from most recent data point from the database
    cursor.execute('SELECT interval_end FROM consumption ORDER BY start_time DESC LIMIT 1')
    result = cursor.fetchone()

    print(f"Most recent data point in database: {result[0] if result else 'None'}")

    # Check if end_period was specified, if not use the most recent interval_end
    if end_period != result[0]:
        fetch_start_period = result[0]
        print(f"Fetching data from {fetch_start_period} to {end_period}...")
        # Initial page of data
        data = read_url(get_initial_url(fetch_start_period, end_period), api_key)
    else:
        print("No new data to fetch.")
        data = None

    while True and data is not None:
        # Process the current page of data
        for datapoint in data['results']:
            consumption = datapoint['consumption']
            start_time = datapoint['interval_start']
            # print(f"From: {datapoint['interval_start']} To: {datapoint['interval_end']} Consumption: {datapoint['consumption']} kWh")
            # summary.add_consumption(start_time, consumption)
            cursor.execute("INSERT OR REPLACE INTO consumption (start_time, interval_end, consumption) VALUES (?, ?, ?)", (start_time, datapoint['interval_end'], consumption))

        # Check if there is a next page of data
        if data['next'] is not None:
            data = read_url(data['next'], api_key)
        else:
            break

    # Get the interval_end from most recent data point from the database
    cursor.execute('SELECT interval_end FROM consumption ORDER BY start_time DESC LIMIT 1')
    result = cursor.fetchone()
    end_period = result[0]

    conn.commit()

    print(f"Data fetched up to: {end_period} from {start_period}")

    cursor.execute('SELECT start_time, consumption FROM consumption WHERE start_time >= ? AND start_time <= ? ORDER BY start_time', (start_period, end_period))
    for row in cursor.fetchall():
        summary.add_consumption(row[0], row[1])

    conn.close()

    summary.print_summary()

if __name__ == "__main__":
    main()
