"""
Script Name: Parcel_History_Update.py

Purpose: Update the Parcel_History layer in the SDE database
required for the Parcel History layer in the GIS database.  This script will
be run annually to update the Parcel History table with the new parcels and
inactive parcels.  
Requirements: The script requires the following layers and folder locations:
1. Parcel Master - The master parcel layer
2. Parcel History - The parcel history layer
3. Parcels_toPoint - The parcel points layer
4. C:\\temp\\gis\\Workspace.gdb - The workspace geodatabase


Author: Amy Fish
Date: 11/5/24

TODO: 1. add county and ppno when inserting new records
      
"""
import arcpy
import sys 
import smtplib
import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import time
import traceback
from contextlib import contextmanager
from time import strftime

#Change this year with each update
current_year = "2026"
previous_year = str(int(current_year) - 1)

#Set the constants
subject = "Parcel History update"
sender_email = "infosys@trpa.org"
receiver_email = "afish@trpa.gov"

year_to_update = f"b{current_year}Active"

# What the update actually did, filled in by the steps as they write to Parcel_History
recap = {
    "new": [],                  # APNs of the parcels inserted
    "obsolete": [],             # APNs of the parcels set to inactive in find_obsolete_records
    "active_flag_changed": 0,   # rows whose IsActive/Status changed in populate_new_fields
    "current_apn_updated": 0,   # rows written by update_current_apn
    "years_active_updated": 0,  # rows written by build_years_active
    "attributes_updated": 0,    # rows whose address/land use/county/PPNO changed in update_attributes
}

def load_credentials(path):
    creds = {}
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or "=" not in line:
                continue
            key, value = line.split("=", 1)
            creds[key.strip()] = value.strip()
    return creds


_creds = load_credentials(os.path.join(os.path.dirname(os.path.abspath(__file__)), "passwords.txt"))

# Set the database connection. Versioned edits require the creation of a connection file
server_name = "sql12"
database_name = "sde"
username = _creds["sde_username"]
password = _creds["sde_password"]
database_connection = 'db_connections/HistoryConnectionFile.sde'

# Define the existing layers

parcel_master = f"F:\\GIS\\PARCELUPDATE\\Workspace\\Vector.sde\\SDE.Parcels\\SDE.Parcel_Master"
parcel_history = database_connection + "\\SDE.Parcels\\SDE.Parcel_History"
master_parcel_history = "F:\\GIS\\PARCELUPDATE\\Workspace\\Vector.sde\\SDE.Parcels\\SDE.Parcel_History"   # default version
Parcels_toPoint_Path = f"F:\\GIS\\PARCELUPDATE\\Workspace\\Vector.sde\\SDE.Parcels\\SDE.ParcelPoints"

# Define the output layers
new_output_layer = "c:\\temp\\gis\\Workspace.gdb\\New_Parcels"
inactive_output_layer = "c:\\temp\\gis\\Workspace.gdb\\Inactive_Parcels"
selection_layer_new = f"c:\\temp\\gis\\Workspace.gdb\\Parcels{current_year}joinedtoHistory_TEMP"  # This has all of the parcel 2025 joined to parcel history
selection_layer_inactive = "c:\\temp\\gis\\Workspace.gdb\\ParcelHistoryjoinedtoParcels" + current_year + "_TEMP"  # This has all of the parcel 2025 joined to parcel history

# Function to remap the fields of an input layer
def remap_fields(output_layer):
    try:
        # Remove Parcels_toPoint_2023 from the field name
        arcpy.AlterField_management(output_layer, "Parcels_toPoint_" + current_year + "_APN", "APN", "APN")
        arcpy.AlterField_management(output_layer, "Parcels_toPoint_" + current_year + "_PPNO", "PPNO", "PPNO")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_Status", "Status", "Status")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_IsActive", "IsActive", "IsActive")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_APN_Current", "APN_Current", "APN_Current")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_APNS_CURRENT", "APNS_CURRENT", "APNS_CURRENT")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_Current_Address", "Current_Address", "Current_Address")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2006Active", "b2006Active", "b2006Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2007Active", "b2007Active", "b2007Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2008Active", "b2008Active", "b2008Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2009Active", "b2009Active", "b2009Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2010Active", "b2010Active", "b2010Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2011Active", "b2011Active", "b2011Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2012Active", "b2012Active", "b2012Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2013Active", "b2013Active", "b2013Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2014Active", "b2014Active", "b2014Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2015Active", "b2015Active", "b2015Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2016Active", "b2016Active", "b2016Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2017Active", "b2017Active", "b2017Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2018Active", "b2018Active", "b2018Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2019Active", "b2019Active", "b2019Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2020Active", "b2020Active", "b2020Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2021Active", "b2021Active", "b2021Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2022Active", "b2022Active", "b2022Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2023Active", "b2023Active", "b2023Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2024Active", "b2024Active", "b2024Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2025Active", "b2025Active", "b2025Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2026Active", "b2026Active", "b2026Active")
        arcpy.AlterField_management(output_layer, "SDE_Parcel_History_Years_Active", "Years_Active", "Years_Active")
        # Next year add arcpy.AlterField_management(output_layer, "SDE_Parcel_History_b2027Active", "b2027Active", "b2027Active")
    
        print("Field names changed")
        
  

    except arcpy.ExecuteError:
        print(arcpy.GetMessages(2))
        sys.exit()

    except Exception as e:
        print(e)
        sys.exit()

def add_missing_records(input_layer, target_layer, output_layer, join_field):
    try:
        # Set the workspace environment
        arcpy.env.workspace = arcpy.Describe(input_layer).path
        
        # Create a join layer
        # Specify the type of join - Options are KEEP_COMMON and KEEP_ALL
        join_type = 'KEEP_ALL' 
    
        # Join both layers
        Parcel_History_Layer_Joined = arcpy.management.AddJoin(input_layer, join_field, target_layer, join_field, join_type)

        # Copy the newly joined data and then remove the join 
        arcpy.management.CopyFeatures(Parcel_History_Layer_Joined, selection_layer_new)
        
        # Clean up
        arcpy.management.RemoveJoin(Parcel_History_Layer_Joined)
        
        # Select features where the join field in the target layer is null (which means there is a missing record)
        temp_layer = arcpy.SelectLayerByAttribute_management(selection_layer_new,"NEW_SELECTION", "SDE_Parcel_History_APN IS NULL")
        arcpy.env.workspace = database_connection

        # Copy the selected missing features to a new feature class
        # But first let's see how many features there are in parcel_history before we put in the new records
        count = int(arcpy.GetCount_management(temp_layer).getOutput(0))
        arcpy.CopyFeatures_management(temp_layer, output_layer)
        print(f"{count} missing records identified and saved to {output_layer}.")
        
        # Only do the following if count is greater than 0
        if count > 0:
            # Change the field name
            remap_fields(output_layer)
            # Set multiple values in output_layer to another field

            # ToDO: Populate the PPNO field and County field
            with arcpy.da.UpdateCursor(output_layer, ["IsActive", "APN_Current", "APNS_CURRENT", "APN","STATUS", "b2006Active","b2007Active","b2008Active","b2009Active","b2010Active",
                                                    "b2011Active","b2012Active","b2013Active","b2014Active","b2015Active","b2016Active","b2017Active","b2018Active","b2019Active",
                                                    "b2020Active","b2021Active","b2022Active","b2023Active", "Years_Active","b2024Active", "b2025Active", "b2026Active"
                                                    ]) as cursor:
                for row in cursor:
                    row[0] = "1"                #IsActive
                    row[1] = row[3]             #APN_Current
                    row[2] = row[3]             #APNS_Current
                    row[4] = "Active"           #Status
                    row[5] = "0"                #2006 Active
                    row[6] = "0"                #2007 Active
                    row[7] = "0"                #2008 Active
                    row[8] = "0"                #2009 Active
                    row[9] = "0"                #2010 Active
                    row[10] = "0"               #2011 Active
                    row[11] = "0"               #2012 Active
                    row[12] = "0"               #2013 Active
                    row[13] = "0"               #2014 Active
                    row[14] = "0"               #2015 Active
                    row[15] = "0"               #2016 Active
                    row[16] = "0"               #2017 Active
                    row[17] = "0"               #2018 Active
                    row[18] = "0"               #2019 Active
                    row[19] = "0"               #2020 Active
                    row[20] = "0"               #2021 Active
                    row[21] = "0"               #2022 Active
                    row[22] = "0"               #2023 Active
                    row[23] = ""                #Years Active    - Set this later in the script
                    row[24] = "0"               #2024 Active
                    row[25] = "0"               #2025 Active
                    # Next year add #2027 Active and set 2026 active to 0
                    row[26] = "1"               #2026 Active
                    cursor.updateRow(row)

            
            # Get record count of the target layer
            count = int(arcpy.GetCount_management(target_layer).getOutput(0))
            print(f"Number of records in target layer: {count}")
            fields = ["SHAPE@", "APN","IsActive", "APN_Current", "APNS_CURRENT", "APN","STATUS", "b2006Active","b2007Active","b2008Active","b2009Active","b2010Active",
                                                    "b2011Active","b2012Active","b2013Active","b2014Active","b2015Active","b2016Active","b2017Active","b2018Active","b2019Active",
                                                    "b2020Active","b2021Active","b2022Active","b2023Active","b2024Active", "Years_Active", "b2025Active", "b2026Active"]

            values = [list(row) for row in arcpy.da.SearchCursor(output_layer, fields)]
                        

            arcpy.ChangeVersion_management(target_layer,'TRANSACTIONAL', version_name_full, '')
            edit = arcpy.da.Editor(database_connection)
            edit.startEditing(False, True)
            edit.startOperation()
            iCursor = arcpy.da.InsertCursor(target_layer, fields)   
            for row in values:
                iCursor.insertRow(row)
                recap["new"].append(row[1])         # APN
            # Save the changes
            edit.stopOperation()
            count = int(arcpy.GetCount_management(target_layer).getOutput(0))
            print(f"Number of records in target layer: {count}")
        
        else:
            print(f"No new parcels to add.")

    except arcpy.ExecuteError:
        print(arcpy.GetMessages(2))
        sys.exit()

    except Exception as e:
        print(e)
        sys.exit()

# Create find_obsolete_records function
def find_obsolete_records(input_layer, target_layer, join_field):
    try:
        print("Finding obsolete records")
        # Set the workspace environment
        arcpy.env.workspace = arcpy.Describe(target_layer).path
        
        # Create a join layer
        inactive_selection_layer = arcpy.management.AddJoin(target_layer, join_field, input_layer, join_field, 'KEEP_ALL' )
        
        # Copy the newly joined data and then remove the join 
        arcpy.management.CopyFeatures(inactive_selection_layer, selection_layer_inactive)
        
        # Clean up
        arcpy.management.RemoveJoin(inactive_selection_layer)
                    
        temp_layer = arcpy.SelectLayerByAttribute_management(selection_layer_inactive,"SUBSET_SELECTION", "Parcels_toPoint_" +  current_year + "_APN IS NULL AND SDE_Parcel_History_IsActive = 1")
        arcpy.CopyFeatures_management(temp_layer, inactive_output_layer)
        
        # Get the count of parcels to update to inactive 
        count = int(arcpy.GetCount_management(temp_layer).getOutput(0))
        print(f"{count} obsolete records identified that need to be updated.")

        # Only do the following if count is greater than 0
        if count > 0:
            #arcpy.env.workspace = database_connection
            update_list = [row[0] for row in arcpy.da.SearchCursor(temp_layer, "SDE_Parcel_History_APN")]        
            # Update the IsActive field to 0 and b2023Active to 0 
            with arcpy.da.UpdateCursor(target_layer, ["APN", "IsActive", year_to_update, "Status"]) as cursor:
                print("Updating records")
                for row in cursor:
                    apn_key = row[0]
                    # Check if the APN is in the list of inactive parcels
                    if row[0] in update_list:
                        row[1] = "0"                # IsActive
                        row[2] = "0"                # Current Year Active
                        row[3] = "Inactive"         # Status
                        cursor.updateRow(row)
                        recap["obsolete"].append(row[0])
                    
            # Stop the edit session to save the changes
            edit.stopOperation()

    except arcpy.ExecuteError:
        print(arcpy.GetMessages(2))
        sys.exit()

    except Exception as e:
        print(e)
        sys.exit()

def populate_new_fields():
    try:
        arcpy.env.workspace = database_connection

        # Set b2023Active to true in parcel_master if the parcel is active
        print(f"Populating Active fields")

        # Create a dictionary of APNs and IsActive values from 2025 Parcels
        Parcel_Poly_Current = "Parcel_Poly_Current"
        arcpy.MakeFeatureLayer_management(parcel_master,Parcel_Poly_Current)
        apnDict = dict([(r[0], r[1]) for r in arcpy.da.SearchCursor(Parcel_Poly_Current, ["APN","APN"])])
        print("Created dictionary")
        
        with arcpy.da.UpdateCursor(parcel_history, ["APN", "IsActive", "Status"]) as cursor:    
            # Get the APN from the row
            for row in cursor:
                apn = row[0]
                original = list(row)
                # Check if the APN is in the dictionary
                if apn in apnDict:
                    row[1] = 1
                    row[2] = "Active"
                else:
                    row[1] = 0
                    row[2] = "Inactive"
                if row != original:         # only write rows that actually changed
                    cursor.updateRow(row)
                    recap["active_flag_changed"] += 1

        edit.stopOperation()
        del Parcel_Poly_Current
    
    except arcpy.ExecuteError:
        print(f"Arcpy error: {arcpy.GetMessages(2)}")
        sys.exit()

    except Exception as e:
        # Get line number of error
        exc_type, exc_obj, tb = sys.exc_info()
        fname = os.path.split(tb.tb_frame.f_code.co_filename)[1]
        f = tb.tb_frame
        lineno = tb.tb_lineno
        print(f"Error on line: {lineno}")
        print(f"General error: {e}")
        print(f"{exc_type} {fname} {tb.tb_lineno}")
        sys.exit()

def build_years_active():
    try:
        with arcpy.da.UpdateCursor(parcel_history, ["APN", "IsActive", "Years_Active", "Status", year_to_update]) as cursor:
            for row in cursor:
                original = list(row)
                years_active = ""
                if str(row[1]) == "1": #Is Active
                    row[3] = "Active"
                    row[4] = 1

                    existing_years = [y.strip() for y in str(row[2] or "").split(",") if y.strip() and y.strip() != "None"]
                    if current_year in existing_years:
                        years_active = ",".join(existing_years)     # already listed (script was run twice)
                    else:
                        years_active = ",".join([current_year] + existing_years)

                    if years_active != row[2]:
                        row[2] = years_active


                if row != original:         # only write rows that actually changed
                    cursor.updateRow(row)
                    recap["years_active_updated"] += 1

        edit.stopOperation()
        print ("Finished building Years Active: "+ time.strftime("%Y-%m-%d %H:%M:%S"))

    except arcpy.ExecuteError:
        print("Arcpy error:" + str(arcpy.GetMessages(2)))

    except Exception as e:
        # Get line number of error
        exc_type, exc_obj, tb = sys.exc_info()
        fname = os.path.split(tb.tb_frame.f_code.co_filename)[1]
        f = tb.tb_frame
        lineno = tb.tb_lineno
        print("Error on line: " + str(lineno))
        print ("General error:" + str(e))
        print(exc_type, fname, tb.tb_lineno)

def update_current_apn():
    try:
        # For inactive parcels, update the Current APN and Current APNs        
        print("Updating Current APN and Current APNs. Start time: : " + time.strftime("%Y-%m-%d %H:%M:%S"))
        
        # Join Parcel_Poly_2023
        currentapns_join = "C:\\temp\\gis\\Workspace.gdb\\CurrentAPNs_Join"
        temp_layer = arcpy.SelectLayerByAttribute_management(parcel_history,"NEW_SELECTION", "IsActive = 0")
        
        # Buffer temp_layer - This is necessary because the point may not get an overlap of the new parcels
        temp_layer_buffer = "C:\\temp\\gis\\Workspace.gdb\\CurrentAPNs_Buffer"
        arcpy.analysis.Buffer(temp_layer, temp_layer_buffer, "1 Feet", "FULL", "ROUND", "NONE", None, "PLANAR")
        arcpy.analysis.SpatialJoin(temp_layer_buffer, parcel_master, currentapns_join, "JOIN_ONE_TO_MANY")
        i = 0
        print ("starting check at time: "+ time.strftime("%Y-%m-%d %H:%M:%S"))

        # Read the join table once (it used to be queried again for every inactive parcel, which took
        # about two hours). Rows come back ordered by APN_1, so each parcel's list is in ascending order.
        # {APN: (last APN_1 as text, "APN_1, APN_1, ..." with duplicates removed)}
        current_by_apn = {}
        with arcpy.da.SearchCursor(currentapns_join, ["APN", "APN_1"], sql_clause=(None, "ORDER BY APN_1 ASC")) as cur:
            for join_apn, join_apn_1 in cur:
                current, all_apns = current_by_apn.get(join_apn, ("", ""))
                current = str(join_apn_1)
                if current != "None" and current not in all_apns:
                    all_apns += current + ", "
                current_by_apn[join_apn] = (current, all_apns)
        current_by_apn = {k: (c, a[:-2] if a.endswith(", ") else a) for k, (c, a) in current_by_apn.items()}
        print(f"Read {len(current_by_apn)} parcels from the join table: " + time.strftime("%Y-%m-%d %H:%M:%S"))

        #with arcpy.da.UpdateCursor(parcel_history, ["APN", "APN_Current", "APNS_CURRENT"], "IsActive = 0") as cursor:
        with arcpy.da.UpdateCursor(parcel_history, ["APN", "APN_Current", "APNS_CURRENT", "IsActive", "Status", year_to_update]) as cursor:
            for row in cursor:
                original = list(row)
                new_currentapn_string = ""
                new_all_apns_string = ""
                old_currentapn_string = ""
                old_all_apns_string = ""

                # If Active, update the Current APN and Current APNs
                if row[3] == 1:
                    row[1] = row[0]     # Current APN
                    row[2] = row[0]     # Current APNs
                    row[4] = "Active"   # Status              

                else:
                    apn = row[0]
                    row[4] = "Inactive"     # Status
                    row[5] = 0              # current year Active for inactive parcels
                    old_currentapn_string = str(row[1])
                    old_all_apns_string = str(row[2])
                    new_currentapn_string, new_all_apns_string = current_by_apn.get(apn, ("", ""))

                    # Update if value has changed and is not empty
                    if new_currentapn_string != old_currentapn_string:
                        row[1] = new_currentapn_string

                    if (new_all_apns_string != old_all_apns_string) and (new_all_apns_string != ""):
                        row[2] = new_all_apns_string

                # only write rows that actually changed
                if row != original:
                    cursor.updateRow(row)
                    i += 1

        edit.stopOperation()
        del temp_layer
        del temp_layer_buffer
        del currentapns_join
        recap["current_apn_updated"] = i
        print("Number of records updated: " + str(i))
        print("Finished updating Current APN and Current APNs: : " + time.strftime("%Y-%m-%d %H:%M:%S"))

    except arcpy.ExecuteError:
        print("Arcpy error:" + str(arcpy.GetMessages(2)))
        sys.exit()

    except Exception as e:
        # Get line number of error
        exc_type, exc_obj, tb = sys.exc_info()
        fname = os.path.split(tb.tb_frame.f_code.co_filename)[1]
        f = tb.tb_frame
        lineno = tb.tb_lineno
        print("Error on line: " + str(lineno))
        print ("General error:" + str(e))
        print(exc_type, fname, tb.tb_lineno)
        sys.exit()

def update_attributes():
    try:      
        luDict = dict([(r[0], (r[1],r[2])) for r in arcpy.da.SearchCursor(parcel_master, ["APN","APO_ADDRESS","EXISTING_LANDUSE"])])
        luCountyDict = dict([(r[0], (r[1],r[2])) for r in arcpy.da.SearchCursor(parcel_master, ["APN","JURISDICTION","PPNO"])])
        
        i = 0
        with arcpy.da.UpdateCursor(parcel_history, ["APN_Current","Current_Address", "LandUse_Description", "JURISDICTION", "PPNO"]) as cursor:    
            
            for row in cursor:
                i += 1
                apn_current = row[0]   #joinFieldValue is populated with APN
                # Set value to emtpy string if dictionary key does not exist
                try:
                    master_address = luDict[apn_current][0].strip()
                except KeyError:
                    master_address = "" 
                try:
                    master_landuse =  luDict[apn_current][1].strip()
                except KeyError:
                    master_landuse = ""
                try:
                    master_county =  luCountyDict[apn_current][0].strip()
                except KeyError:
                    master_county = ""
                try:
                    master_ppno =  luCountyDict[apn_current][1]

                except KeyError:
                    master_ppno = ""

                history_address = row[1]
                history_landuse = row[2]
                history_county = row[3]
                history_ppno = row[4]

                # if master_address is not equal to the current address, update the current address
                update = False
                if master_address != history_address:
                    row[1] = master_address
                    update = True
                if master_landuse != history_landuse:
                    row[2] = master_landuse
                    update = True
                if master_county != history_county:
                    row[3] = master_county
                    update = True
                if master_ppno != history_ppno:
                    # CHECK TO SEE IF MASTER_PPNO IS NOT NULL OR EMPTY
                    if master_ppno != "" and master_ppno is not None:
                        row[4] = master_ppno
                        update = True

                if update:
                    cursor.updateRow(row)
                    recap["attributes_updated"] += 1
        edit.stopOperation()

    except arcpy.ExecuteError:
        print("Arcpy error:" + str(arcpy.GetMessages(2)))
        sys.exit()

    except Exception as e:
        # Get line number of error
        exc_type, exc_obj, tb = sys.exc_info()
        fname = os.path.split(tb.tb_frame.f_code.co_filename)[1]
        f = tb.tb_frame
        lineno = tb.tb_lineno
        print("Error on line: " + str(lineno))
        print ("General error:" + str(e))
        print(exc_type, fname, tb.tb_lineno)
        sys.exit()

def ensure_year_field(history_path):
    """Add b<year>Active to Parcel_History (same type as last year's field) if it does not exist.

    A versioned table cannot have a field added, so the SDE.Parcels feature dataset that holds it is
    unregistered as versioned for the change (after compressing, so nothing is lost) and registered
    again afterwards. This needs the data owner's connection and no one else editing or using any
    layer in the feature dataset."""
    existing = {f.name.upper(): f for f in arcpy.ListFields(history_path)}
    if year_to_update.upper() in existing:
        print(f"{year_to_update} already exists in Parcel_History")
        return

    types = {"SmallInteger": "SHORT", "Integer": "LONG", "BigInteger": "LONG", "String": "TEXT",
             "Double": "DOUBLE", "Single": "FLOAT"}
    template = existing.get(f"B{previous_year}ACTIVE")
    field_type = types.get(template.type, "SHORT") if template else "SHORT"
    field_length = template.length if template is not None and field_type == "TEXT" else None
    print(f"Adding {year_to_update} ({field_type}) to Parcel_History")

    # Parcel_History is versioned through the SDE.Parcels feature dataset it lives in, so the
    # feature dataset (not the table) is unregistered (compressing first so no edits are lost),
    # the field is added, and the feature dataset is registered again.
    dataset_path = os.path.dirname(history_path)
    is_versioned = arcpy.Describe(dataset_path).isVersioned
    if is_versioned:
        print(f"{dataset_path} is versioned: unregistering it to add the field")
        arcpy.management.UnregisterAsVersioned(dataset_path, "NO_KEEP_EDIT", "COMPRESS_DEFAULT")
    try:
        arcpy.management.AddField(history_path, year_to_update, field_type, field_length=field_length)
    finally:
        if is_versioned:
            arcpy.management.RegisterAsVersioned(dataset_path, "NO_EDITS_TO_BASE")
            print(f"{dataset_path} registered as versioned again")
    print(f"Added {year_to_update}")


def send_email(subject_line, body):
    """Email the result. A mail problem is printed but never stops or fails the update."""
    try:
        msg = MIMEMultipart()
        msg["From"] = sender_email
        msg["To"] = receiver_email
        msg["Subject"] = subject_line
        msg.attach(MIMEText(body, "plain"))
        with smtplib.SMTP("mail.smtp2go.com", 25) as smtpObj:
            smtpObj.ehlo()
            smtpObj.starttls()
            smtpObj.sendmail(sender_email, receiver_email, msg.as_string())
        print("Email sent to " + receiver_email)
    except Exception as e:
        print("Could not send email: " + str(e))


timings = []    # (step name, seconds), filled in as the update runs


@contextmanager
def step(name):
    """Time one step of the update, print it as soon as it finishes and keep it for the summary."""
    start = time.time()
    print(f"[{time.strftime('%H:%M:%S')}] START {name}")
    try:
        yield
    finally:
        seconds = time.time() - start
        timings.append((name, seconds))
        print(f"[{time.strftime('%H:%M:%S')}] DONE  {name}: {format_seconds(seconds)}")


def format_seconds(seconds):
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


def recap_text(max_listed=50):
    def listed(apns):
        shown = ", ".join(sorted(str(a) for a in apns)[:max_listed])
        return shown + (f", ... and {len(apns) - max_listed} more" if len(apns) > max_listed else "")

    lines = [f"Parcel_History recap for {current_year}:",
             f"  New parcels added:                     {len(recap['new']):,}"]
    if recap["new"]:
        lines.append("      " + listed(recap["new"]))
    lines.append(f"  Obsolete parcels set to inactive:      {len(recap['obsolete']):,}")
    if recap["obsolete"]:
        lines.append("      " + listed(recap["obsolete"]))
    lines += [f"  Rows with IsActive/Status changed:     {recap['active_flag_changed']:,}",
              f"  Rows with Current APN(s) updated:      {recap['current_apn_updated']:,}",
              f"  Rows with Years Active updated:        {recap['years_active_updated']:,}",
              f"  Rows with address/land use/county/PPNO updated: {recap['attributes_updated']:,}"]
    return "\n".join(lines)


def timing_summary():
    total = sum(s for _, s in timings) or 1
    lines = [f"  {format_seconds(s):>9}  {s / total:5.0%}  {name}"
             for name, s in sorted(timings, key=lambda t: t[1], reverse=True)]
    return "Time per step (slowest first):\n" + "\n".join(lines)


def run_update():
    global edit, version_name_full

    #1. Set the workspace environment
    print ("Process started: "+ time.strftime("%Y-%m-%d %H:%M:%S"))
    arcpy.env.overwriteOutput = True
    inWorkspace = r"F:\GIS\PARCELUPDATE\Workspace\Vector.sde"
    arcpy.env.workspace = inWorkspace

    # The scratch geodatabase for the temporary layers must exist (error 000210 means it does not)
    scratch_gdb = "c:\\temp\\gis\\Workspace.gdb"
    if not arcpy.Exists(scratch_gdb):
        os.makedirs(os.path.dirname(scratch_gdb), exist_ok=True)
        arcpy.management.CreateFileGDB(os.path.dirname(scratch_gdb), os.path.basename(scratch_gdb))
        print("Created " + scratch_gdb)

    # Add the new year's field to Parcel_History if it is missing. This has to happen on the master
    # (default) version, before the edit version is created, so the version sees the new field.
    with step("ensure_year_field"):
        ensure_year_field(master_parcel_history)

    Parcels_toPoint = "Parcels_toPoint"
    arcpy.MakeFeatureLayer_management(Parcels_toPoint_Path,Parcels_toPoint)

    #make a copy of the layer
    with step("Copy ParcelPoints to scratch"):
        ParcelPoints = arcpy.CopyFeatures_management(Parcels_toPoint, f"c:\\temp\\gis\\Workspace.gdb\\Parcels_toPoint_{current_year}")
    setup_start = time.time()

    # Replace these variables with your actual values
    input_layer = ParcelPoints

    # Set up version and connection
    new_version_name = "Parcel_History_" + strftime("%Y-%m-%d")
    parent_version = "SDE.DEFAULT"
    version_name_full = "SDE." + new_version_name
    version_list = arcpy.da.ListVersions(inWorkspace)
    version_exists = any(v.name == version_name_full for v in version_list)

    if version_exists:
        # Delete the version
        arcpy.management.DeleteVersion(inWorkspace, version_name_full)

    # Create a new version
    arcpy.CreateVersion_management(inWorkspace, parent_version, new_version_name, "PUBLIC")

    arcpy.CreateDatabaseConnection_management(
        out_folder_path='db_connections/',
        out_name="HistoryConnectionFile.sde",
        database_platform="SQL_SERVER",  # Replace with your DBMS type (e.g., ORACLE, SQL_SERVER, POSTGRESQL)
        instance=server_name,
        database=database_name,
        account_authentication="DATABASE_AUTH",  # Use "OPERATING_SYSTEM" for OS authentication
        username=username,
        password=password,
        version_type='TRANSACTIONAL',
        version=version_name_full
    )

    history_fc = 'History_Feature_Class'
    arcpy.MakeFeatureLayer_management(parcel_history,history_fc)
    if year_to_update not in [f.name for f in arcpy.ListFields(history_fc)]:
        sys.exit(f"Parcel_History has no {year_to_update} field. Add it (short integer, same as b{previous_year}Active) before running.")
    arcpy.ChangeVersion_management(history_fc,'TRANSACTIONAL', version_name_full, '')
    edit = arcpy.da.Editor(database_connection)
    edit.startEditing(False, True)

    timings.append(("Create version, connection and edit session", time.time() - setup_start))

    try:
        # Find missing records
        with step("add_missing_records"):
            add_missing_records(input_layer, history_fc, new_output_layer, "APN")

        # Find active parcels that are now obsolete
        with step("find_obsolete_records"):
            find_obsolete_records(input_layer, parcel_history, "APN")

        # Set the current year's Active field for all active parcels
        with step("populate_new_fields"):
            populate_new_fields()

        # Update Current APN and Current APNs for Inactive parcels
        with step("update_current_apn"):
            update_current_apn()

        # Build Years Active String
        with step("build_years_active"):
            build_years_active()

        # Update address and land use and jurisdiction. Run this after updating current parcel
        with step("update_attributes"):
            update_attributes()
    except BaseException:
        # Throw away the partial edits so the version is not left half-updated
        try:
            edit.stopEditing(False)
        except Exception:
            pass
        raise

    #All done! Clean up and save
    with step("Save edits (stopEditing)"):
        edit.stopEditing(True)
    print ("Process completed: "+ time.strftime("%Y-%m-%d %H:%M:%S"))
    return version_name_full


if __name__ == "__main__":
    try:
        version_used = run_update()
        print("\n" + recap_text() + "\n\n" + timing_summary())
        send_email("SUCCESS - " + subject,
                   f"Parcel_History feature class updated for {current_year}.\n"
                   f"Edits are in version {version_used}. Reconcile and post it to publish the changes.\n\n"
                   + recap_text() + "\n\n" + timing_summary())
    except BaseException as e:      # includes sys.exit() calls inside the functions
        # a bare sys.exit() inside a function is how those functions report an error, so it counts as a failure
        print("FAILED: " + traceback.format_exc())
        send_email("FAILURE - " + subject,
                   f"The Parcel_History update for {current_year} failed. No edits were saved.\n\n"
                   + (f"Reason: {e.code}\n\n" if isinstance(e, SystemExit) and e.code else "")
                   + traceback.format_exc()
                   + "\n\n" + timing_summary())
        sys.exit(1)
