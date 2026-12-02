#--------------------------------------------------------------------------------------------------------#
# import packages and modules
import arcpy
import pandas as pd
from time import strftime
import utils
import os

# environment settings
arcpy.env.overwriteOutput = True
arcpy.env.outputCoordinateSystem = arcpy.SpatialReference(26910)

#Create database connection 
inWorkspace = "F:\GIS\PARCELUPDATE\Workspace\Vector.sde"
arcpy.env.workspace = inWorkspace

# Specify the name of the new version and the parent version
new_version_name = "Parcel_Point_Update_" + strftime("%Y-%m-%d")
#new_version_name = "Parcel_Update_2026-11-10"
parent_version = "SDE.DEFAULT"
version_name_full = "SDE." + new_version_name
version_list = arcpy.da.ListVersions(inWorkspace)
version_exists = any(version.name == version_name_full for version in version_list)

# Create the version if it does not exist yet (an existing one from earlier today is reused)
if version_exists:
    print(f"Version {version_name_full} already exists, using it")
else:
    arcpy.CreateVersion_management(inWorkspace, parent_version, new_version_name, "PUBLIC")
    print(f"Created version {version_name_full}")


# Create Local Database Connection
# Enterprise geodatabase connection parameters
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

server_name = "sql12"
database_name = "sde"
username = _creds["sde_username"]
password = _creds["sde_password"]

arcpy.CreateDatabaseConnection_management(
    out_folder_path='db_connections/',
    out_name="ConnectionFile.sde",
    database_platform="SQL_SERVER",  # Replace with your DBMS type (e.g., ORACLE, SQL_SERVER, POSTGRESQL)
    instance=server_name,
    database=database_name,
    account_authentication="DATABASE_AUTH",  # Use "OPERATING_SYSTEM" for OS authentication
    username=username,
    password=password,
    version_type='TRANSACTIONAL',
    version=version_name_full
)

points_fc_path = r'SDE.Parcels\SDE.ParcelPoints'
new_points_fc = "F:/GIS/PARCELUPDATE/Workspace/ParcelStaging.gdb/Parcel_Points"
old_fc = 'Old_Feature_Class'

arcpy.MakeFeatureLayer_management(points_fc_path,old_fc)

database_connection = 'db_connections/ConnectionFile.sde'
arcpy.ChangeVersion_management(old_fc,'TRANSACTIONAL', version_name_full, '')
edit = arcpy.da.Editor(database_connection)
edit.startEditing(False, True)
    
#Delete all the rows in points_fc_path
arcpy.DeleteRows_management(old_fc)

#ADF 12/1/26 - Parcel_points was not being updated in staging. Going to create that here
if arcpy.Exists(new_points_fc):
    arcpy.management.Delete(new_points_fc)

#Recreate new_points_fc off of Parcel_Master in SDE
# (default version of the master, same as the Parcel_Master the other scripts read; one point inside each parcel)
parcel_master_fc = os.path.join(inWorkspace, "SDE.Parcels", "SDE.Parcel_Master")
arcpy.management.FeatureToPoint(parcel_master_fc, new_points_fc, "INSIDE")

# Selet the Parcel_points where Within_TRPA_BNDY = 1
# (only if Parcel_Master carries that field; the master only holds parcels inside the boundary otherwise)
boundary_field = next((f.name for f in arcpy.ListFields(new_points_fc) if f.name.upper() == "WITHIN_TRPA_BNDY"), None)
if boundary_field:
    temp_layer = arcpy.SelectLayerByAttribute_management(new_points_fc,"NEW_SELECTION", f"{boundary_field} = 1")
else:
    print("Parcel_Master has no WITHIN_TRPA_BNDY field, so every point is appended")
    temp_layer = new_points_fc

# Append the selected points to the ParcelPoints
arcpy.Append_management(temp_layer, old_fc, "NO_TEST")

#Save and stop the edit session
edit.stopOperation()
edit.stopEditing(True)
print("Parcel Points updated successfully")

# -------------------------------------------------------------------
# Now update the Regional Parcels
# -------------------------------------------------------------------
# Feature classes
parcels_fc_path = r'SDE.Parcels\SDE.Parcel_Regional'
new_parcels_fc = "F:/GIS/PARCELUPDATE/Workspace/ParcelStaging.gdb/Parcel_County_Staging"
old_fc = 'Old_Feature_Class'

arcpy.MakeFeatureLayer_management(parcels_fc_path,old_fc)

database_connection = 'db_connections/ConnectionFile.sde'
arcpy.ChangeVersion_management(old_fc,'TRANSACTIONAL', version_name_full, '')
edit = arcpy.da.Editor(database_connection)
edit.startEditing(False, True)

    
#Delete all the rows in the Regional parcels layer
arcpy.DeleteRows_management(old_fc)

# Append the Parcels from Parcel_County_Staging.  It includes outside the boundary some of the values in parcel_Master
arcpy.Append_management(new_parcels_fc, old_fc, "NO_TEST")

#Save and stop the edit session
edit.stopOperation()
edit.stopEditing(True)
print("Regional Parcels updated successfully")