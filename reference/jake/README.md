# Example FAST-NA Cloud REST API Integration

`fasta_cloud_client.py` is a Python script that uses the REST API for FAST-NA Cloud to check service availability, report current usage, and scan FASTA files.

The script has built-in help documentation, listing the commands with:
```console
python3 fastna_cloud_client.py --help
```
and similarly providing information about each individual command, e.g.:
```console
python3 fastna_cloud_client.py scan --help
```

## Installation and Requirements

When you expanded `fastna_cloud_client.tgz`, it should have contained three things:

- This README
- `fastna_cloud_client.py`: the Python script to run
- `requirements.txt`: list of required Python packages

To ensure the required packages are installed, run the following command:
```console
pip3 install -r requirements.txt
```


## Login Information

To use any command, you will need to know your FAST-NA Cloud user ID and API key, both of which can be retrieved from Shopify page for [FAST-NA Cloud API Key Distribution](https://www.fastnascanner.com/pages/fast-na-cloud-api-key-distribution).

You can provide these to `fastna_cloud_client` as environment variables.
On Mac or Linux in a `bash` or `zsh` shell (or similar), this can be done with: 
```bash
export FASTNA_USER_ID="your user id"
export FASTNA_API_KEY="your API key"
```


## Checking Login and Service Availability

To check that your login credentials are working and that the service is running, run:
```console
python3 fastna_cloud_client.py health
```

This should print out a report saying that the service is running.

If the login credentials are not correct, you will instead get an error saying that the request was unauthorized.


## Checking Usage Limits

To check the limits on your current plan and how much has been used, run:
```console
python3 fastna_cloud_client.py usage
```

## Scanning FASTA Files

To run a biosecurity scan a nucleic acid FASTA file, run:
```console
python3 fastna_cloud_client.py scan [FASTA file]
```

This will upload each FASTA files to FAST-NA Cloud for
processing. 
The client then polls the server for results, downloads the result JSON when ready, and writes it to the specified output directory (defaulting to the current directory) with the same name as the FASTA uploaded but a `.json` extension instead of the original FASTA extension.

To run biosecurity scans on a batch of nucleic acid FASTA files, run:
```console
python3 fastna_cloud_client.py scan -l [FASTA files]
```
The additional `-l` argument tells the client to pace its queries in order to stay under the rate limits that FAST-NA Cloud places on repeated API calls.
